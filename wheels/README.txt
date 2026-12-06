Wheels (.whl) of the third-party packages listed in ../requirements.txt, so computers without internet can install them.
install.py installs them into <connection store folder>/site-packages/pyXY, which every Hyperion skill puts on sys.path:
  Windows  %APPDATA%\Hyperion\site-packages\py312
  macOS    ~/Library/Application Support/Hyperion/site-packages/py312
  Linux    ~/.config/hyperion/site-packages/py313
Fill this folder with:  python3 install.py --download-wheels  [--platform win_amd64 --python-version 3.12]
