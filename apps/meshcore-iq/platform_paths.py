import os,sys
from pathlib import Path

def resource(name):
    """Public bundled assets; writable user data stays outside the bundle."""
    if getattr(sys,'frozen',False):
        external=Path(sys.executable).parent/name
        if external.is_file():return external
        return Path(getattr(sys,'_MEIPASS',Path(__file__).parent))/name
    return Path(__file__).parent/name

def user_data():
    if sys.platform=='win32':return Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'RadioMesh IQ'
    if sys.platform=='darwin':return Path.home()/'Library/Application Support/RadioMesh IQ'
    return Path(os.environ.get('XDG_DATA_HOME',str(Path.home()/'.local/share')))/'radiomesh-iq'
