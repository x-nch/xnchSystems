"""
llama.cpp completion endpoint for security agent.
"""
import subprocess
import json
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Security Agent Completion")

class CompletionRequest(BaseModel):
    prompt: str
    temperature: float = 0.7
    max_tokens: int = 2000

@app.post("/completion")
async def generate_completion(request: CompletionRequest):
    try:
        # Note: llama-cli needs to be installed from llama.cpp
        result = subprocess.run(
            ['llama-cli', '-m', './llama3-8b-instruct/Meta-Llama-3-8B-Instruct.Q4_K_M.gguf', '-p', request.prompt],
            capture_output=True,
            text=True,
            timeout=60
        )

        return {
            'completion': result.stdout,
            'prompt': request.prompt,
            'model': 'llama3-8b-instruct'
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
