def send(client, conversation_id: str, content: str):
    return client.post(
        f"/api/conversations/{conversation_id}/agent/messages",
        json={"content": content, "model_mode": "manual-glm", "reasoning_effort": "low"},
    )
