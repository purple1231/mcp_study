import asyncio
import base64
from datetime import datetime, timezone
import httpx
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types
import os

# ============================================
# 서버 초기화
# ============================================
app = Server("toggl-server")

BASE_URL = "https://api.track.toggl.com/api/v9"

def get_auth_header():
    """API 토큰으로 Basic Auth 헤더 생성"""
    api_token = os.environ.get("TOGGL_API_TOKEN")
    if not api_token:
        raise ValueError("TOGGL_API_TOKEN 환경변수가 없어요!")
    # Toggl은 api_token:api_token 형식 사용
    credentials = base64.b64encode(f"{api_token}:api_token".encode()).decode()
    return {
        "Authorization": f"Basic {credentials}",
        "Content-Type": "application/json"
    }

# ============================================
# 도구 목록 정의
# ============================================
@app.list_tools()
async def list_tools():
    return [
        types.Tool(
            name="start_timer",
            description="Toggl 타이머를 시작합니다",
            inputSchema={
                "type": "object",
                "properties": {
                    "description": {
                        "type": "string",
                        "description": "작업 설명 (예: '미팅', '코딩')"
                    },
                    "workspace_id": {
                        "type": "integer",
                        "description": "워크스페이스 ID (없으면 기본값 사용)"
                    }
                },
                "required": ["description"]
            }
        ),
        types.Tool(
            name="stop_timer",
            description="현재 실행 중인 Toggl 타이머를 멈춥니다",
            inputSchema={
                "type": "object",
                "properties": {}
            }
        ),
        types.Tool(
            name="view_timers",
            description="최근 타임 엔트리 목록을 봅니다",
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "가져올 개수 (기본값: 10)",
                        "default": 10
                    }
                }
            }
        )
    ]

# ============================================
# 도구 실행
# ============================================
@app.call_tool()
async def call_tool(name: str, arguments: dict):

    if name == "start_timer":
        result = await start_timer(
            arguments["description"],
            arguments.get("workspace_id")
        )
        return [types.TextContent(type="text", text=result)]

    elif name == "stop_timer":
        result = await stop_timer()
        return [types.TextContent(type="text", text=result)]

    elif name == "view_timers":
        result = await view_timers(arguments.get("limit", 10))
        return [types.TextContent(type="text", text=result)]

    else:
        return [types.TextContent(type="text", text=f"알 수 없는 도구: {name}")]

# ============================================
# 실제 API 호출 함수들
# ============================================
async def get_workspace_id():
    """기본 워크스페이스 ID 가져오기"""
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{BASE_URL}/me",
            headers=get_auth_header()
        )
        resp.raise_for_status()
        return resp.json()["default_workspace_id"]

async def start_timer(description: str, workspace_id: int = None) -> str:
    """타이머 시작"""
    try:
        if not workspace_id:
            workspace_id = await get_workspace_id()

        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

        payload = {
            "description": description,
            "workspace_id": workspace_id,
            "start": now,
            "duration": -1,          # -1 = 현재 진행 중
            "created_with": "toggl-mcp-server"
        }

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{BASE_URL}/workspaces/{workspace_id}/time_entries",
                headers=get_auth_header(),
                json=payload
            )
            resp.raise_for_status()
            data = resp.json()

        return (
            f"✅ 타이머 시작!\n"
            f"📝 작업: {data['description']}\n"
            f"🕐 시작: {data['start']}\n"
            f"🆔 ID: {data['id']}"
        )
    except Exception as e:
        return f"❌ 오류: {str(e)}"

async def stop_timer() -> str:
    """현재 실행 중인 타이머 중지"""
    try:
        # 1. 현재 실행 중인 타이머 가져오기
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{BASE_URL}/me/time_entries/current",
                headers=get_auth_header()
            )
            resp.raise_for_status()
            current = resp.json()

        if not current:
            return "⚠️ 현재 실행 중인 타이머가 없어요!"

        entry_id = current["id"]
        workspace_id = current["wid"]

        # 2. 타이머 중지
        async with httpx.AsyncClient() as client:
            resp = await client.patch(
                f"{BASE_URL}/workspaces/{workspace_id}/time_entries/{entry_id}/stop",
                headers=get_auth_header()
            )
            resp.raise_for_status()
            data = resp.json()

        # 경과 시간 계산
        duration_sec = data.get("duration", 0)
        minutes = duration_sec // 60
        seconds = duration_sec % 60

        return (
            f"⏹️ 타이머 중지!\n"
            f"📝 작업: {data['description']}\n"
            f"⏱️ 경과: {minutes}분 {seconds}초\n"
            f"🕐 시작: {data['start']}\n"
            f"🕑 종료: {data['stop']}"
        )
    except Exception as e:
        return f"❌ 오류: {str(e)}"

async def view_timers(limit: int = 10) -> str:
    """최근 타임 엔트리 목록"""
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{BASE_URL}/me/time_entries",
                headers=get_auth_header()
            )
            resp.raise_for_status()
            entries = resp.json()

        if not entries:
            return "📭 타임 엔트리가 없어요!"

        # 최신순 정렬 후 limit 개수만
        entries = sorted(entries, key=lambda x: x["start"], reverse=True)[:limit]

        result = f"📋 최근 타임 엔트리 (최대 {limit}개)\n"
        result += "─" * 40 + "\n"

        for e in entries:
            desc = e.get("description", "(설명 없음)")
            start = e.get("start", "")[:16].replace("T", " ")
            duration = e.get("duration", 0)

            # 진행 중인 항목은 duration이 음수
            if duration < 0:
                dur_str = "⏳ 진행 중"
            else:
                minutes = duration // 60
                dur_str = f"{minutes}분"

            result += f"• {desc} | {start} | {dur_str}\n"

        return result
    except Exception as e:
        return f"❌ 오류: {str(e)}"

# ============================================
# 서버 실행
# ============================================
async def main():
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())

if __name__ == "__main__":
    asyncio.run(main())
