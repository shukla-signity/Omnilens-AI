def upload(client, data: bytes, name: str = "doc.pdf", content_type: str = "application/pdf"):
    """POST a PDF to /documents the way a browser form would."""
    return client.post("/documents", files={"file": (name, data, content_type)})
