from app.damapql.app_bootstrap import create_app
from app.damapql.dch_settings import APP_NAME

port = 8998
title = f"{APP_NAME} APP"
description = f"API for the {APP_NAME} platform"
app = create_app(port, title, description)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=port,
        reload=False,
    )