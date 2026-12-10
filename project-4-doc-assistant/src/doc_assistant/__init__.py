"""Document assistant (Project 4): ask questions about your documents, get answers with sources.

Pipeline (one milestone at a time):
    load (M1) -> clean (M1) -> chunk (M1) -> embed + store in pgvector (M2)
    -> retrieve (M3) -> answer with Gemini, citing the chunks it used (M4)
"""
