from unittest import IsolatedAsyncioTestCase

from fastapi import FastAPI

from .. import httpserver
from . import Config, HttpClient, MIME_JSON

app = FastAPI()


@app.get("/")
async def health():
    return {"status": "ok"}


@app.post("/")
async def echo(data: dict):
    return data


class TestHttpClient(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        port = await httpserver.run(httpserver.Config(app, "127.0.0.1:0"))
        self.addAsyncCleanup(httpserver.stop)
        self.url = f"http://127.0.0.1:{port}/"
        self.client = HttpClient(Config(timeout=1))
        self.addAsyncCleanup(self.client.aclose)

    async def test_get(self):
        self.client.set_retry_count(5)
        assert await self.client.get(self.url) == {"status": "ok"}

    async def test_post(self):
        data = {"py-matrix": "ok"}
        assert await self.client.post(self.url, MIME_JSON, param=data) == data
