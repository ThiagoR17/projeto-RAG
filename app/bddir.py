from sqlalchemy import Column, Integer, String, ForeignKey
from sqlalchemy.orm import relationship
from .database import Base

class TemaDocumento(Base):
    """
    Armazena os temas (ex: 'Contratos Solvi') e o caminho
    para a PASTA onde os documentos daquele tema estão.
    """
    __tablename__ = "temas_documento"

    id = Column(Integer, primary_key=True, index=True)
    nome = Column(String, unique=True, index=True, nullable=False)
    
    #  "armazenar os caminhos das pastas"
    caminho_pasta = Column(String, nullable=False) 

    # Define o relacionamento: Um tema tem muitos títulos
    titulos_secao = relationship("TituloSecao", back_populates="tema")

class TituloSecao(Base):
    """
    Armazena os títulos de seção (ex: 'OBJETO DO CONTRATO')
    associados a um tema específico.
    """
    __tablename__ = "titulos_secao"

    id = Column(Integer, primary_key=True, index=True)
    titulo = Column(String, index=True, nullable=False)
    
    # Define o relacionamento: Muitos títulos pertencem a um tema
    tema_id = Column(Integer, ForeignKey("temas_documento.id"))
    tema = relationship("TemaDocumento", back_populates="titulos_secao")