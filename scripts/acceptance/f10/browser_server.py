import os, sys, time, tempfile, subprocess, json
from pathlib import Path

PASSWORD='f10-local-only'
KEY='f10-test-key'
BASE='http://127.0.0.1:9996'
P='/admin/api'

def serve(root):
    from admin.state import password_hash
    os.environ.update(RAG_ADMIN_PASSWORD_HASH=password_hash(PASSWORD))
    import api, config, uvicorn
    from vector_store import VectorStore
    from rag_pipeline import RAGPipeline
    config.KNOWLEDGE_BASES['support']['data_dir']=root/'source'
    def embed(self,text):
        if 'F10 BLOCK MARKER' in text and (root/'hold').exists():
            (root/'entered').touch()
            deadline=time.monotonic()+90
            while (root/'hold').exists():
                if time.monotonic()>deadline: raise TimeoutError('test barrier')
                time.sleep(.05)
        return [1.,float(len(text)%17+1),.5]
    VectorStore._create_embedding=embed
    RAGPipeline._generate_answer=lambda self,*a,**k:'local test answer'
    api.generate=lambda entry,text: {'profile':'demo','result':{'label':'ok'},'model':'local-test','usage':{'embedding_tokens':0},'response_time_ms':1}
    uvicorn.run(api.app,host=os.getenv('F10_BIND','127.0.0.1'),port=9996,access_log=False)


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='f10-b-browser-') as tmp:
        root=Path(tmp); (root/'source').mkdir(); (root/'source'/'a.md').write_text('Original test document')
        os.environ.update(RAG_DB_DIR=str(root/'db'),RAG_ADMIN_ROOT=str(root/'rag'),RAG_ADMIN_ENABLED='1',RAG_ADMIN_INSECURE_LOCAL='1',RAG_API_AUTH_ENABLED='false',RAG_GENERATION_PROFILES_DIR='',RAG_PROFILES_DIR='',RAG_PACKAGES_DIR='',RAG_CLIENTS_FILE='',RAG_RATE_LIMIT_ENABLED='false',OPENAI_API_KEY='local-test-no-provider')
        serve(root)
