from fastapi import APIRouter
from fastapi.responses import HTMLResponse

# The dashboard keeps the API key in the browser, where a script on this page could read
# it. So this page names one exact version, and the browser refuses files that differ
# from it. A new version needs new hashes:
#   curl -s <url> | openssl dgst -sha384 -binary | openssl base64 -A
SWAGGER = 'https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0'
SCRIPT_HASH = 'fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+'
STYLE_HASH = 'z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc'

PAGE = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Sentry API</title>
    <link rel="icon" href="/icon.png" />
    <link rel="stylesheet" href="{SWAGGER}/swagger-ui.css"
      integrity="sha384-{STYLE_HASH}" crossorigin="anonymous" />
  </head>
  <body>
    <div id="swagger-ui"></div>
    <script src="{SWAGGER}/swagger-ui-bundle.js"
      integrity="sha384-{SCRIPT_HASH}" crossorigin="anonymous"></script>
    <script>
      SwaggerUIBundle({{ url: '/openapi.json', dom_id: '#swagger-ui' }});
    </script>
  </body>
</html>
"""

router = APIRouter(include_in_schema=False)


@router.get('/docs')
async def docs() -> HTMLResponse:
    return HTMLResponse(PAGE)
