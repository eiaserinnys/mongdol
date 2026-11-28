import argparse
import hashlib
import io
from pathlib import Path
import urllib.request
import zipfile

from common import PRET_VF

SHA256 = '3090ccde0442bb347aa7685d9ba8b17436a60682df6e8f92a9a670de14056e22'
URL = 'https://github.com/orioncactus/pretendard/releases/download/v1.3.9/Pretendard-1.3.9.zip'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path)
    args = parser.parse_args()
    target = Path(PRET_VF)
    if args.source:
        data = args.source.read_bytes()
    elif target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == SHA256:
        print(f'{target}: sha256 {SHA256}')
        return
    else:
        request = urllib.request.Request(URL, headers={'User-Agent': 'Mongdol-font-build'})
        with urllib.request.urlopen(request) as response:
            archive = zipfile.ZipFile(io.BytesIO(response.read()))
            name = next(n for n in archive.namelist() if n.endswith('public/variable/PretendardVariable.ttf'))
            data = archive.read(name)
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        raise ValueError(f'Unexpected Pretendard SHA256: {digest}')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    print(f'{target}: sha256 {digest}')


if __name__ == '__main__':
    main()
