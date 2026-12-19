import json
from pydantic import BaseModel, Field, ConfigDict
class Settings(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    top_k: int=Field(ge=1,le=20)
    max_tokens: int=Field(ge=1,le=4096)
    temperature: float=Field(ge=0,le=2,allow_inf_nan=False)

def table(db):
    db.execute('CREATE TABLE IF NOT EXISTS profile_settings(mode TEXT PRIMARY KEY, payload TEXT NOT NULL)')
def saved(state):
    with state.db() as db:
        table(db)
        return {r['mode']:Settings.model_validate_json(r['payload']).model_dump() for r in db.execute('SELECT * FROM profile_settings')}
def apply_saved(state,settings,managed):
    for mode,values in saved(state).items():
        if mode not in managed or mode not in settings: raise ValueError('Unknown saved profile')
        settings[mode].update(values)
