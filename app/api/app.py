from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.dashboard import router as dashboard
from app.api.docs import router as docs
from app.api.routes.health import router as health
from app.api.routes.schedules import router as schedules
from app.api.routes.settings import public as sign_in
from app.api.routes.settings import router as settings
from app.api.routes.system import router as system
from app.api.routes.updates import router as updates
from app.core.version import __version__
from app.schemas.system import Error
from app.services.errors import SystemCommandError
from app.services.settings import SettingsError


def create_app() -> FastAPI:
    app = FastAPI(
        title='Sentry',
        description='System management API',
        version=__version__,
        docs_url=None,  # replaced by app.api.docs
        redoc_url=None,
    )

    @app.exception_handler(SystemCommandError)
    async def system_command_error_handler(
        request: Request, exc: SystemCommandError
    ) -> JSONResponse:
        error = Error(code=exc.code, out=exc.out, err=exc.err)
        return JSONResponse(status_code=exc.http_status, content=error.model_dump())

    @app.exception_handler(SettingsError)
    async def settings_error_handler(
        request: Request, exc: SettingsError
    ) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content={'detail': str(exc)})

    app.include_router(health)
    app.include_router(system)
    app.include_router(schedules)
    app.include_router(sign_in)
    app.include_router(settings)
    app.include_router(updates)
    app.include_router(docs)
    app.include_router(dashboard)

    return app


app = create_app()
