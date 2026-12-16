"""
Веб-адаптер: FastAPI + WebSocket.

Любой клиент подключается к /ws/{client_id} — client_id хранится в браузере
(localStorage) и играет роль external_id.
"""
import asyncio
import threading
from fastapi import FastAPI, WebSocket
from fastapi.responses import HTMLResponse
import uvicorn

from core.models import IncomingMessage
from .base import SourceAdapter


HTML = """<!doctype html>
<meta charset=utf-8>
<h3>Чат-бот</h3>
<div id=log style="height:300px;overflow:auto;border:1px solid #ccc;padding:8px"></div>
<input id=in placeholder="Сообщение..." style="width:70%">
<button onclick="send()">Отправить</button>
<script>
const cid = localStorage.getItem('cid') || (crypto.randomUUID());
localStorage.setItem('cid', cid);
const ws = new WebSocket(`ws://${location.host}/ws/${cid}`);
const log = document.getElementById('log');
ws.onmessage = e => log.innerHTML += `<div><b>Бот:</b> ${e.data}</div>`;
function send(){
  const t = document.getElementById('in').value.trim(); if(!t) return;
  log.innerHTML += `<div><b>Я:</b> ${t}</div>`;
  ws.send(t); document.getElementById('in').value='';
}
document.getElementById('in').addEventListener('keydown', e=>{
  if(e.key==='Enter') send();
});
</script>"""


class WebAdapter(SourceAdapter):
    source = "web"

    def __init__(self, service, port: int = 8000):
        super().__init__(service)
        self.port = port
        self.clients = {}           # client_id -> WebSocket
        self.loop = None

    def start(self):
        app = FastAPI()
        adapter = self

        @app.on_event("startup")
        async def _on_start():
            adapter.loop = asyncio.get_event_loop()

        @app.get("/")
        async def index():
            return HTMLResponse(HTML)

        @app.websocket("/ws/{client_id}")
        async def ws(websocket: WebSocket, client_id: str):
            await websocket.accept()
            adapter.clients[client_id] = websocket
            try:
                while True:
                    text = await websocket.receive_text()
                    msg = IncomingMessage("web", client_id, text)
                    replies = await asyncio.get_event_loop().run_in_executor(
                        None, adapter.service.handle, msg)
                    for r in replies:
                        await websocket.send_text(r.text)
            except Exception:
                pass
            finally:
                adapter.clients.pop(client_id, None)

        uvicorn.run(app, host="0.0.0.0", port=self.port, log_level="warning")

    def send(self, msg):
        ws = self.clients.get(msg.external_id)
        if not ws or not self.loop:
            return
        try:
            asyncio.run_coroutine_threadsafe(ws.send_text(msg.text), self.loop)
        except Exception:
            pass