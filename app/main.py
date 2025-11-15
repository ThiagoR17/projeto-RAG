from fastapi import FastAPI, HTTPException, Depends, Form
from pydantic import BaseModel
from .storage import load_chunks_from_json, build_index, load_index, search_index
from .auth import verify_token
from .config import settings

app = FastAPI()

@app.get("/")
def root():
    return {"message": "API RAG está rodando!"}


class BuildRequest(BaseModel):
    json_path: str = "data/chunks.json"

class QueryRequest(BaseModel):
    pergunta: str
    k: int | None = None
    lambda_mmr: float | None = None
    min_score: float | None = None
    use_mmr: bool | None = None
    use_hybrid: bool | None = None
    alpha: float | None = None
    #campos no json de exemplo
    Pasta: str | None = None
    Documento: str | None = None

@app.post("/build", dependencies=[Depends(verify_token)])
def build(req: BuildRequest):
    ids, texts, items = load_chunks_from_json(req.json_path)
    index = build_index(ids, texts, items)
    return {"status": "ok", "count": len(texts)}

@app.post("/search", dependencies=[Depends(verify_token)])
def search(req: QueryRequest):
    try:
        extra_params = {}
        if req.lambda_mmr is not None:
            extra_params["lambda_mmr"] = req.lambda_mmr
        if req.min_score is not None:
            extra_params["min_score"] = req.min_score
        if req.use_mmr is not None:
            extra_params["use_mmr"] = req.use_mmr
        if req.use_hybrid is not None:
            extra_params["use_hybrid"] = req.use_hybrid
        if req.alpha is not None:
            extra_params["alpha"] = req.alpha
        hits = search_index(req.pergunta, req.k, **extra_params)
        #novos filtros de busca
        if req.Pasta is not None:
            extra_params["filter_path"] = req.Pasta
        if req.Documento is not None:
            extra_params["filter_doc_id"] = req.Documento

        if req.Pasta is not None:
            extra_params["filter_pasta"] = req.Pasta
        if req.Documento is not None:
            extra_params["filter_document"] = req.Documento

        hits = search_index(req.pergunta, req.k, **extra_params)    
        # NÃO envie textos sensíveis completos nos logs
        return {"hits": hits}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Endpoint simples para emissão de token (demo apenas - não use em prod sem hardening)
from jose import jwt
@app.post("/token")
def token(username: str = Form(...), password: str = Form(...)):
    # demo: validar usuário localmente (em produção use IdP)
    if username == "admin" and password == "senha_forte":
        payload = {"sub": username}
        tok = jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
        return {"access_token": tok, "token_type": "bearer"}
    raise HTTPException(status_code=401, detail="credenciais inválidas")
