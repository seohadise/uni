import httpx


class BotAPIError(Exception):
    def __init__(self, code, description="", retry_after=0):
        super().__init__(f"Telegram Bot API error ({code})")
        self.code = code
        self.description = description
        self.retry_after = retry_after


class ServiceBotAPI:
    def __init__(self, token):
        self.base_url = f"https://api.telegram.org/bot{token.strip()}"

    async def call(self, http, method, **payload):
        try:
            response = await http.post(f"{self.base_url}/{method}", json=payload)
            result = response.json()
        except (ValueError, httpx.HTTPError):
            raise BotAPIError(0) from None
        if not isinstance(result, dict):
            raise BotAPIError(0)
        if response.is_success and result.get("ok"):
            return result.get("result")
        raise BotAPIError(
            result.get("error_code", response.status_code),
            result.get("description", ""),
            (result.get("parameters") or {}).get("retry_after", 0),
        )
