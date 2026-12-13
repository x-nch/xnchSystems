import json
from typing import Any, Protocol, cast

import gradio as gr


class StackClient(Protocol):
    def status(self) -> dict[str, Any]: ...
    def stacks(self) -> dict[str, Any]: ...
    def activate(self, stack_id: int) -> dict[str, Any]: ...
    def deactivate(self) -> dict[str, Any]: ...
    def load(self, name: str) -> dict[str, Any]: ...
    def unload(self, name: str) -> dict[str, Any]: ...
    def chat(self, messages: list[dict[str, str]], model: str | None = None) -> dict[str, Any]: ...


def build_ui(client: StackClient) -> gr.Blocks:
    def refresh_status() -> str:
        return json.dumps(client.status(), indent=2)

    def stacks_df() -> list[list[Any]]:
        data = client.stacks()
        return [[s["id"], s["name"], s["users"], len(s["models"])] for s in data["stacks"]]

    def activate(stack_id: float) -> str:
        return json.dumps(client.activate(int(stack_id)), indent=2)

    def deactivate() -> str:
        return json.dumps(client.deactivate(), indent=2)

    def load_model(name: str) -> str:
        return json.dumps(client.load(name), indent=2)

    def unload_model(name: str) -> str:
        return json.dumps(client.unload(name), indent=2)

    def send_chat(message: str, history: list[dict[str, str]]) -> tuple[list[dict[str, str]], str]:
        if not message.strip():
            return history, ""
        try:
            reply = client.chat([{"role": "user", "content": message}])
            assistant = reply["content"]
        except Exception as exc:  # noqa: BLE001 - surface any daemon error in the chat
            assistant = f"error: {exc}"
        return history + [
            {"role": "user", "content": message},
            {"role": "assistant", "content": assistant},
        ], ""

    with gr.Blocks(title="xnch LLM Stack") as demo:
        gr.Markdown("# xnch LLM Stack")
        with gr.Tab("Chat"):
            chatbot = gr.Chatbot()
            message = gr.Textbox(label="Message")
            send = gr.Button("Send", variant="primary")
            send.click(send_chat, [message, chatbot], [chatbot, message])
        with gr.Tab("Computer Use"):
            gr.Markdown(
                "Upload a screenshot and describe the task (REST endpoint `/computer-use`)."
            )
        with gr.Tab("Security"):
            gr.Markdown("Security research tab (REST endpoint `/security`).")
        with gr.Tab("Media Gen"):
            gr.Markdown("Media generation is not available yet (worker not installed).")
        with gr.Tab("WebUI Dev"):
            gr.Markdown("Web UI / code generation tab (REST endpoint `/webui`).")
        with gr.Tab("Settings"):
            gr.Dataframe(
                headers=["id", "name", "users", "#models"], value=stacks_df, interactive=False
            )
            stack_id = gr.Number(label="Stack id", value=1, precision=0)
            with gr.Row():
                activate_btn = gr.Button("Activate", variant="primary")
                deactivate_btn = gr.Button("Deactivate")
            model_name = gr.Textbox(label="Model name")
            with gr.Row():
                load_btn = gr.Button("Load model")
                unload_btn = gr.Button("Unload model")
            status_box = gr.Code(label="Daemon status", language="json", value="{}")
            activate_btn.click(activate, [stack_id], [status_box])
            deactivate_btn.click(deactivate, None, [status_box])
            load_btn.click(load_model, [model_name], [status_box])
            unload_btn.click(unload_model, [model_name], [status_box])
            refresh = gr.Button("Refresh status")
            refresh.click(refresh_status, None, [status_box])
    return cast(gr.Blocks, demo)


def main(daemon_url: str) -> None:
    from ..clients.rest import RestClient

    build_ui(RestClient(daemon_url)).launch(server_name="127.0.0.1", server_port=7860, share=False)
