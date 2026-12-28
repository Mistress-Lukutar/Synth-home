"""Main FastAPI application factory for the ZigbeeHUB WebUI."""

import asyncio
import json
from contextlib import asynccontextmanager

import structlog
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.config import get_settings
from app.db import async_session, engine
from app.dependencies import require_auth, require_auth_sse
from app.exceptions import setup_exception_handlers
from app.middleware.logging import StructuredLoggingMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.routers import (
    api_keys,
    auth,
    connection,
    custom_widgets,
    devices,
    graphs,
    groups,
    logs,
    network,
    node_registry,
    panels,
    settings,
)
from app.services import z2m_client
from app.scheduler_engine import get_scheduler, start_scheduler, stop_scheduler
from app.services import sse_manager
from app.services.log_stream import (
    install_capture_handler,
    install_log_filter,
    log_stream,
    pump_to_sse,
)
from app.services.auth_service import LoginThrottle
from app.services.device_state_manager import DeviceStateManager
from app.services.event_bus import EventBus
from app.services.hub_service import HubService

logger = structlog.get_logger(__name__)


def configure_logging(log_level: str) -> None:
    """Configure structlog and stdlib logging (call once at startup)."""
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.dev.ConsoleRenderer(),
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    import logging

    logging.basicConfig(level=getattr(logging, log_level.upper()))
    # Mirror every record into the in-memory log stream (Settings page log
    # panel). Idempotent: configure_logging runs in both main() and the app.
    install_capture_handler()
    # Per-node verbosity filter (trigger nodes expose a log_level field).
    install_log_filter()


def _sse_bridge(event_type: str, payload: dict) -> None:
    """Bridge domain events to SSE manager (non-blocking)."""
    asyncio.create_task(sse_manager.broadcast(event_type, payload))


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings_obj = get_settings()
    configure_logging(settings_obj.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Login throttle state (single-process uvicorn)
        app.state.login_throttle = LoginThrottle()

        # First-run admin bootstrap
        from app.services import auth_service

        async with async_session() as db:
            was_created, generated_password = await auth_service.bootstrap_admin(
                db, settings_obj.admin_password
            )
        if was_created and generated_password is not None:
            logger.warning(
                "Generated admin password (change after first login): " + generated_password
            )

        # Domain event bus
        event_bus = EventBus()
        app.state.event_bus = event_bus

        # Device state manager - single source of truth for persisted state
        device_state_manager = DeviceStateManager()
        app.state.device_state_manager = device_state_manager

        # One-time cleanup of all-false color_caps cached by the broken
        # 0x4002 (ColorLoopActive) parser, so the poll re-reads 0x400A.
        try:
            await device_state_manager.sanitize_color_caps()
        except Exception:
            logger.exception("sanitize_color_caps_failed")

        # Hub service (stateful singleton bound to app lifespan)
        hub_service = HubService(event_bus=event_bus, state_manager=device_state_manager)
        app.state.hub_service = hub_service

        # Group manager (CRUD + Z2M membership sync over the hub link)
        from app.services.group_manager import GroupManager

        app.state.group_manager = GroupManager(hub_service)
        async with async_session() as db:
            await app.state.group_manager.load_names(db)
        hub_service.set_group_name_resolver(app.state.group_manager.get_group_name)

        # Apply the persisted transition default to the Z2M client.
        from app.routers.settings import (
            apply_log_settings,
            read_availability_timeout,
            read_log_settings,
            read_transition,
        )

        z2m_client.set_transition_seconds(await read_transition())

        # Re-apply persisted log verbosity (root level, node default, per-logger).
        apply_log_settings(await read_log_settings())

        # Node registry (populated once at startup)
        from app.services.node_registry import create_node_registry

        node_registry = create_node_registry()
        app.state.node_registry = node_registry

        # Custom widget packages: scan the store and mirror every installed
        # widget into the node registry + executor map.
        from app.services.custom_widget_store import CustomWidgetStore
        from app.services.node_executors.custom_widget import sync_custom_widgets

        widget_store = CustomWidgetStore(settings_obj.widgets_dir)
        app.state.custom_widget_store = widget_store
        sync_custom_widgets(widget_store.scan(), node_registry)

        # Encrypted API keys: warm the plaintext cache used by network
        # commands for ${NAME} placeholder substitution.
        from app.services.api_key_store import api_key_store

        await api_key_store.load_all()

        # Panel state + graph executor
        from app.services.graph_executor import GraphExecutor
        from app.services.panel_state_service import PanelStateService

        panel_state_service = PanelStateService(event_bus=event_bus)
        app.state.panel_state_service = panel_state_service

        graph_executor = GraphExecutor(
            hub_service=hub_service,
            panel_state_service=panel_state_service,
            node_registry=node_registry,
            device_state_manager=device_state_manager,
            event_bus=event_bus,
        )
        app.state.graph_executor = graph_executor

        # Panel trigger service (APScheduler + EventBus integration)
        from app.services.panel_trigger_service import PanelTriggerService

        panel_trigger_service = PanelTriggerService(
            scheduler=get_scheduler(),
            graph_executor=graph_executor,
            event_bus=event_bus,
        )
        app.state.panel_trigger_service = panel_trigger_service
        async with async_session() as db:
            await panel_trigger_service.load_all(db)

        # Bridge domain events to SSE. hub_serial is deliberately NOT
        # bridged: mirroring every serial line to every browser amplified
        # bursts into the event loop and the SSE channel.
        for evt in (
            "hub_connected",
            "hub_disconnected",
            "hub_message",
            "panel_output",
            "telemetry_recorded",
            "custom_widgets_changed",
        ):
            event_bus.subscribe(evt, lambda p, e=evt: _sse_bridge(e, p))

        # Scheduler
        start_scheduler()

        # Log panel: live fan-out of captured log records to SSE clients.
        log_stream.bind_loop(asyncio.get_running_loop())
        log_pump_task = asyncio.create_task(pump_to_sse(sse_manager.broadcast))

        # Auto-connect to the configured broker (inside Uvicorn loop).
        port_to_connect = settings_obj.auto_connect_port or settings_obj.z2m_mqtt_server
        if port_to_connect:
            logger.info("auto_connecting_to_port", port=port_to_connect)
            try:
                await hub_service.connect(port_to_connect)
                logger.info("auto_connect_successful", port=port_to_connect)
                # Re-apply the persisted availability timeout (Z2M may have
                # restarted since; the hot apply needs no restart here).
                await hub_service.set_availability_timeout(await read_availability_timeout())
            except Exception as e:  # noqa: BLE001 — best-effort auto-connect
                logger.warning("auto_connect_failed", error=str(e))

        yield

        # Shutdown
        stop_scheduler()
        log_pump_task.cancel()
        await hub_service.disconnect()

    app = FastAPI(
        title="ZigbeeHUB WebUI",
        description="Web interface for ZigbeeHUB over MQTT (Zigbee2MQTT)",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings_obj.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(StructuredLoggingMiddleware)
    app.add_middleware(RateLimitMiddleware, max_requests=200, window_seconds=60)
    app.add_middleware(SecurityHeadersMiddleware)

    app.mount("/static", StaticFiles(directory="static"), name="static")
    setup_exception_handlers(app)

    # Auth router: /api/auth/login is exempt; its other routes use
    # require_auth per-route. All other routers require a bearer token.
    app.include_router(auth)
    app.include_router(api_keys, dependencies=[Depends(require_auth)])
    app.include_router(connection, dependencies=[Depends(require_auth)])
    app.include_router(devices, dependencies=[Depends(require_auth)])
    app.include_router(network, dependencies=[Depends(require_auth)])
    app.include_router(logs, dependencies=[Depends(require_auth)])
    app.include_router(panels, dependencies=[Depends(require_auth)])
    app.include_router(graphs, dependencies=[Depends(require_auth)])
    app.include_router(groups, dependencies=[Depends(require_auth)])
    app.include_router(settings, dependencies=[Depends(require_auth)])
    app.include_router(node_registry, dependencies=[Depends(require_auth)])
    # custom_widgets carries per-route auth: the file route accepts a ?token=
    # query param because the SPA loads design modules via dynamic import().
    app.include_router(custom_widgets)

    @app.get("/health")
    async def health(request: Request) -> dict:
        """Health check endpoint for monitoring."""
        hub = request.app.state.hub_service
        db_ok = False
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SELECT 1"))
            db_ok = True
        except Exception:  # noqa: BLE001, S110 — degraded status is the fallback
            pass
        return {
            "status": "healthy" if db_ok else "degraded",
            "database": "up" if db_ok else "down",
            "hub_connected": hub.is_connected(),
            "hub_port": hub.get_port(),
        }

    @app.get("/events", dependencies=[Depends(require_auth_sse)])
    async def events(request: Request) -> StreamingResponse:
        """Server-Sent Events stream for real-time hub notifications."""
        queue = sse_manager.subscribe()

        async def event_generator():
            try:
                while True:
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=25.0)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    yield f"data: {json.dumps(msg)}\n\n"
            except asyncio.CancelledError:
                pass
            finally:
                sse_manager.unsubscribe(queue)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )

    # SPA fallback — serve built Vue app for all non-API routes
    app.mount("/", StaticFiles(directory="static/dist", html=True), name="spa")

    logger.info("fastapi_application_created")
    return app


def main() -> None:
    """Run the application with uvicorn server."""
    import uvicorn

    settings_obj = get_settings()
    configure_logging(settings_obj.log_level)

    logger.info("starting_uvicorn_server", host=settings_obj.host, port=settings_obj.port)
    uvicorn.run(
        "app.main:create_app",
        host=settings_obj.host,
        port=settings_obj.port,
        factory=True,
        reload=False,
        # Uvicorn's access log would print full request lines including query
        # strings, leaking the SSE auth token. StructuredLoggingMiddleware
        # already logs method/path/status/duration without the query string.
        access_log=False,
    )


if __name__ == "__main__":
    main()
