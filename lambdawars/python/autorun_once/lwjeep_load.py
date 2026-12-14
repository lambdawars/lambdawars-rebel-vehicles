# Loads the Rebel Jeep prototype package (python/lwjeep) in every session.
# Never lets a failure stop the game from starting: results go to lwjeep_load.log in the game folder.
def _lwjeep_load():
    import os
    import traceback

    def note(text):
        try:
            with open(os.path.join(os.getcwd(), 'lwjeep_load.log'), 'a') as f:
                f.write(text + '\n')
        except Exception:
            pass
    try:
        import importlib
        from gamemgr import LoadGamePackage
        importlib.import_module('lwjeep')
        LoadGamePackage('lwjeep')
        import gamemgr
        note('loaded (isclient=%s): unit=%s abilities=%s' % (
            bool(globals().get('isclient', False)),
            'unit_lw_jeep' in gamemgr.dblist['units'],
            sorted(n for n in gamemgr.dblist['abilities'].keys() if n.startswith('lwjeep'))))
    except Exception:
        note(traceback.format_exc())


_lwjeep_load()
