from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    JWT_SECRET: str
    JWT_ALGORITHM: str = "HS256"
    INDEX_PATH: str = "data/faiss.index"
    META_PATH: str = "data/meta.npy"   # metadata (chunks)
    #MODEL_NAME: str = "paraphrase-multilingual-MiniLM-L12-v2"#"paraphrase-multilingual-mpnet-base-v2" #"paraphrase-multilingual-MiniLM-L12-v2"  # sentence-transformers small model
    MODEL_NAME: str = "paraphrase-multilingual-mpnet-base-v2" #
    MODEL_NAME_RERANK: str = "ms-marco-MiniLM-L-6-v2"  # modelo leve para re-rank
    TOP_K: int = 3

    DATABASE_URL: str = "sqlite:///./rag.db"

    class Config:
        env_file = ".env"



settings = Settings()

