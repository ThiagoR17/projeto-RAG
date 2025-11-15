from sentence_transformers import SentenceTransformer, CrossEncoder as cross
import numpy as np
from sklearn.preprocessing import normalize
from .config import settings

_model = None
_model_rerank = None

def get_model():
    global _model
    if _model is None:
        # Force CPU to avoid meta tensor issues on some environments
        _model = SentenceTransformer(settings.MODEL_NAME, device="cpu")
    return _model

def get_rerank_model():
    global _model_rerank
    if _model_rerank is None:
        _model_rerank = cross(settings.MODEL_NAME_RERANK, device="cpu")
    return _model_rerank


def embed_texts(texts: list[str], normalize_embeddings: bool = True) -> np.ndarray:
    """Gera embeddings e normaliza para melhor performance de similaridade"""
    model = get_model()
    emb = model.encode(texts, show_progress_bar=False, convert_to_numpy=True)
    emb = emb.astype("float32")
    
    if normalize_embeddings:
        # Normalização L2 para similaridade cosseno
        emb = normalize(emb, axis=1, norm='l2')
    
    return emb

def rerank_results(query: str, candidate_texts: list[str]) -> list[tuple[int, str, float]]:
    """
    Retorna [(idx, texto, score), ...] em ordem decrescente de relevância.
    """
    reranker = get_rerank_model()
    pairs = [(query, text) for text in candidate_texts]
    scores = reranker.predict(pairs)
    ranked = sorted(
        [(i, t, float(s)) for i, (t, s) in enumerate(zip(candidate_texts, scores))],
        key=lambda x: x[2],
        reverse=True
    )
    return ranked

