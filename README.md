# Sentry

Sentry is a system management application combining a Telegram bot and a FastAPI-based HTTP API.

### Features

- Telegram bot for system management
- FastAPI HTTP API
- API-key authentication
- Health monitoring endpoints
- System management endpoints
- Pydantic request/response validation
- Environment-based configuration
- Automatic OpenAPI/Swagger documentation

### Requirements

- Python 3.15+
- [uv](https://docs.astral.sh/uv/)

### Installation

Clone the repository:

```bash
git clone https://github.com/username/sentry.git
cd sentry
```

### Install dependencies:

```bash
uv sync
```

### Create the environment file:

```bash
cp .env.example .env
```

### Configure the required environment variables in `.env`:

```env
API_KEY=your-secret-api-key
API_TOKEN=your-telegram-bot-token
```

## Create the configuration file:

```bash
cp config.example.json config.json
```

## Configure the required values in `config.json`:

```json
{
    "server": {
        "host": "0.0.0.0",
        "port": 8000
    },
    "bot": {
        "disable": false,
        "allowed_users": ["your-telegram-user-id-or-ids-separated-by-commas"]
    }
}
```
Replace the placeholder with your Telegram user ID or a comma-separated list of user IDs.

### Start the application:

```bash
uv run -m app.main
```