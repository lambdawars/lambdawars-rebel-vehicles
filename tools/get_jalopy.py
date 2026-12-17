# Copies the jalopy (the Half-Life 2: Episode Two muscle car) from your own copy of Half-Life 2 into Lambda Wars.
# Lambda Wars does not include it, and it is Valve's, so it is not stored in this repository.
# Only files that Lambda Wars does not already have are written. Needs Python 3.
#
#   python tools/get_jalopy.py                      (both games in the default Steam library)
#   python tools/get_jalopy.py "D:/SteamLibrary/steamapps/common"
import os
import re
import struct
import sys

DEFAULT_COMMON = 'C:/Program Files (x86)/Steam/steamapps/common'
MODEL_FILES = ['models/vehicle' + ext for ext in ('.mdl', '.vvd', '.dx90.vtx', '.dx80.vtx', '.sw.vtx', '.phy')]


def ReadDirectory(path):
    """File list of a Valve pak: name -> where its bytes are."""
    with open(path, 'rb') as f:
        signature, version, treesize = struct.unpack('<III', f.read(12))
        header = 12
        if version == 2:
            f.read(16)
            header = 28
        tree = f.read(treesize)
    position = [0]

    def Text():
        end = tree.index(b'\0', position[0])
        result = tree[position[0]:end].decode('latin1')
        position[0] = end + 1
        return result

    found = {}
    while True:
        extension = Text()
        if not extension:
            return found
        while True:
            folder = Text()
            if not folder:
                break
            while True:
                name = Text()
                if not name:
                    break
                crc, preload, archive, offset, length, end = struct.unpack_from('<IHHIIH', tree, position[0])
                position[0] += 18
                start = tree[position[0]:position[0] + preload]
                position[0] += preload
                full = (folder + '/' if folder.strip() else '') + name + '.' + extension
                found[full.lower()] = (path, start, archive, offset, length, header + treesize)


def ReadFile(entry):
    path, start, archive, offset, length, dataoffset = entry
    if not length:
        return start
    if archive == 0x7fff:
        offset += dataoffset
    else:
        path = path.replace('_dir.vpk', '_%03d.vpk' % archive)
    with open(path, 'rb') as f:
        f.seek(offset)
        return start + f.read(length)


def MaterialNames(model):
    """Where the model looks for its materials."""
    def Number(offset):
        return struct.unpack_from('<i', model, offset)[0]

    def Text(offset):
        return model[offset:model.index(b'\0', offset)].decode('latin1')

    folders = [Text(Number(Number(216) + 4 * i)).replace('\\', '/') for i in range(Number(212))]
    names = []
    for i in range(Number(204)):
        entry = Number(208) + i * 64
        names.append(Text(entry + Number(entry)))
    return [('materials/' + folder + name + '.vmt').lower() for folder in folders for name in names]


def Main():
    common = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_COMMON
    source = os.path.join(common, 'Half-Life 2', 'ep2', 'ep2_pak_dir.vpk')
    wars = os.path.join(common, 'Lambda Wars', 'lambdawars')
    if not os.path.exists(source):
        sys.exit('Half-Life 2 with Episode Two is needed. Not found: %s' % source)
    if not os.path.isdir(wars):
        sys.exit('Lambda Wars not found: %s' % wars)

    episode = ReadDirectory(source)
    have = ReadDirectory(os.path.join(wars, 'pak01_dir.vpk'))

    wanted = [name for name in MODEL_FILES if name in episode]
    queue = MaterialNames(ReadFile(episode['models/vehicle.mdl']))
    while queue:
        name = queue.pop(0)
        if name not in episode or name in wanted:
            continue
        wanted.append(name)
        if not name.endswith('.vmt'):
            continue
        # Follow every texture and included material the material mentions.
        text = ReadFile(episode[name]).decode('latin1').replace('\\', '/').lower()
        for value in re.findall(r'[\w./-]+', text):
            base = value[len('materials/'):] if value.startswith('materials/') else value
            base = base[:-4] if base.endswith(('.vtf', '.vmt')) else base
            queue.extend(('materials/' + base + '.vtf', 'materials/' + base + '.vmt'))

    written = 0
    for name in wanted:
        target = os.path.join(wars, name)
        if name in have or os.path.exists(target):
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, 'wb') as f:
            f.write(ReadFile(episode[name]))
        print('added', name)
        written += 1
    print('%d files added, %d already there.' % (written, len(wanted) - written))


if __name__ == '__main__':
    Main()
