from app.database import engine, SessionLocal, Base
from app.bddir import TemaDocumento, TituloSecao

CONTRATOS_TITLES = [
    "IDENTIFICAÇÃO DAS PARTES",
    "PARTES",
    "OBJETO",
    "OBJETO DO CONTRATO",
    "OBRIGAÇÕES",
    "DIREITOS",
    "PRAZOS",
    "PRAZO",
    "PENALIDADES",
    "DISPOSIÇÕES GERAIS",
    "DISPOSICOES GERAIS",
    "CLÁUSULAS GERAIS",
    "CLAUSULAS GERAIS",
]

def seed_database():
    print("Iniciando o seeder do banco de dados...")
    
    # Cria as tabelas (se não existirem)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        # 1. Verifica se o tema "Contratos Solvi" já existe
        tema_nome = "Contratos Solvi"
        tema = db.query(TemaDocumento).filter(TemaDocumento.nome == tema_nome).first()

        if tema:
            print(f"Tema '{tema_nome}' já existe. Verificando títulos...")
        else:
            #
            print(f"Criando tema '{tema_nome}'...")
            
           
            caminho_para_pasta = "docs_para_teste/contratos"
           
            tema = TemaDocumento(
                nome=tema_nome,
                caminho_pasta=caminho_para_pasta 
            )
            db.add(tema)
            db.commit()
            db.refresh(tema)
            print(f"Tema '{tema_nome}' criado com caminho '{caminho_para_pasta}'.")

        # 3. Adiciona os títulos de seção para este tema (se não existirem)
        titulos_existentes = {t.titulo for t in tema.titulos_secao}
        novos_titulos_count = 0
        
        for titulo_str in CONTRATOS_TITLES:
            if titulo_str not in titulos_existentes:
                titulo_obj = TituloSecao(titulo=titulo_str, tema=tema)
                db.add(titulo_obj)
                novos_titulos_count += 1
        
        if novos_titulos_count > 0:
            db.commit()
            print(f"{novos_titulos_count} novos títulos de seção adicionados.")
        else:
            print("Nenhum novo título de seção a adicionar.")
            
        print("Seeder concluído com sucesso!")

    except Exception as e:
        db.rollback()
        print(f"Erro ao popular o banco: {e}")
    finally:
        db.close()

if __name__ == "__main__":
    seed_database()