from sqlalchemy.orm import Session, joinedload
from . import bddir

def get_theme_by_name(db: Session, theme_name: str) -> bddir.TemaDocumento | None:
    """
    Busca um tema pelo nome e já carrega (join) seus títulos de seção.
    """
    return db.query(bddir.TemaDocumento) \
             .options(joinedload(bddir.TemaDocumento.titulos_secao)) \
             .filter(bddir.TemaDocumento.nome == theme_name) \
             .first()