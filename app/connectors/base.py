from abc import ABC


class ConnectorError(RuntimeError):
    pass


class BaseConnector(ABC):
    name: str
    mode: str = "demo"

    async def healthcheck(self) -> dict:
        return {"connector": self.name, "status": self.mode}
