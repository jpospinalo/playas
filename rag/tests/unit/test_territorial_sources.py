from langchain_core.documents import Document

from rag.api.query_support import _docs_to_source_groups

TURBO = (
    "Por medio del cual se implementa el Reglamento de Playas del Distrito Portuario, "
    "Logístico, Industrial, Turístico y Comercial de Turbo – Antioquia.md"
)


def test_scope_is_attributed_to_verified_source_fragment_only():
    metadata = {"doc_type": "normativa", "norma": "Decreto 1431 de 2024", "source": TURBO}
    doc = Document(page_content="Artículo 16. Disposiciones.", metadata=metadata)
    fragment = _docs_to_source_groups([doc])[0].fragments[0]
    assert fragment.metadata["ambito_territorial"] == "Turbo, Antioquia"
    assert fragment.metadata["ambito_territorial_local"] is True
    assert doc.metadata == metadata
    assert fragment.content == doc.page_content


def test_unverified_source_cannot_provide_territorial_label():
    doc = Document(
        page_content="Artículo 16.",
        metadata={
            "doc_type": "normativa",
            "norma": "Decreto 1431 de 2024",
            "source": "otro.md",
            "ambito_territorial": "Turbo",
            "ambito_territorial_local": True,
        },
    )
    fragment = _docs_to_source_groups([doc])[0].fragments[0]
    assert "ambito_territorial" not in fragment.metadata
    assert "ambito_territorial_local" not in fragment.metadata
