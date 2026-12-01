import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    parser = argparse.ArgumentParser(description='Package a built Windows CVM release')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    web = root / 'frontend/dist'
    if not (web / 'index.html').is_file():
        parser.error('Build the frontend before packaging.')
    files = [*sorted((root / 'backend').glob('*.py')), root / 'backend/requirements.txt',
             root / 'data/demo.json', root / 'data/technical-jobs.json',
             *(path for path in sorted(web.rglob('*')) if path.is_file())]
    with ZipFile(args.output, 'w', compression=ZIP_DEFLATED) as archive:
        for file in files:
            archive.write(file, file.relative_to(root))


if __name__ == '__main__':
    main()
