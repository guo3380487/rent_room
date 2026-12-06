from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.config import get_settings
from app.domain.models import ChatRequest, ChatResponse
from app.graph.workflow import build_graph
from app.llm import RentalLLM
from app.mcp.adapters import HousingWebAdapter, ZiroomAdapter
from app.mcp.client import MCPClientManager


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    checkpoint_path = Path(settings.langgraph_checkpoint_db)
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    manager = MCPClientManager(settings)
    ziroom = ZiroomAdapter(manager)
    housing = HousingWebAdapter(manager, max_details=settings.max_web_details)
    llm = RentalLLM(settings)
    app.state.llm = llm
    app.state.graph = build_graph(ziroom, housing, settings, llm)
    yield
    await llm.close()


app = FastAPI(title="Rental Agent API", version="0.1.0", lifespan=lifespan)


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/providers/health")
async def providers_health() -> dict[str, object]:
    """Check MCP process startup and tool discovery without searching or opening websites."""
    manager = MCPClientManager(get_settings())
    report: dict[str, object] = {}
    for server in ("ziroom", "housing"):
        try:
            async with manager.connect(server) as connection:
                tools = await connection.list_tools()
            report[server] = {"configured": True, "ok": True, "tools": tools}
        except Exception as exc:  # noqa: BLE001 - report diagnostics for any MCP startup failure
            report[server] = {
                "configured": bool(getattr(manager.settings, f"{server}_mcp_command")),
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }
    return report


@app.post("/api/v1/chat", response_model=ChatResponse)
async def chat(request: ChatRequest) -> ChatResponse:
    thread_id = request.thread_id or str(uuid4())
    initial = {"message": request.message, "thread_id": thread_id}
    if request.criteria:
        initial["criteria"] = request.criteria
    result = await app.state.graph.ainvoke(initial, config={"configurable": {"thread_id": thread_id}})
    return ChatResponse(
        thread_id=thread_id,
        message=result.get("response", ""),
        criteria=result["criteria"],
        listings=result.get("listings", []),
        source_status=result.get("source_status", {}),
        warnings=result.get("warnings", []),
        follow_up_questions=result.get("follow_up_questions", []),
        model_status=result.get("model_status", {}),
    )
