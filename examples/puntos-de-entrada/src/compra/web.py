"""La aplicación web de `compra`."""

from miniweb import App


def crear_app() -> App:
    """Crea la aplicación con todas sus rutas."""
    app = App()
    app.get("/salud", lambda: "ok")
    return app
