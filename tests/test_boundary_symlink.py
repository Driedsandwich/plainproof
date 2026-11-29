"""A checked app must not serve host files through a link."""
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from plainproof.common import app_server

SENTINEL = 'host-file-sentinel-7f2c'


def test_linked_host_file_is_not_served():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        app = tmp / 'app'
        app.mkdir()
        (app / 'index.html').write_text('<html><body>app</body></html>', encoding='utf-8')
        outside = tmp / 'outside.txt'
        outside.write_text(SENTINEL, encoding='utf-8')
        (app / 'linked.txt').symlink_to(outside)
        body = b''
        try:
            with app_server(app) as url:
                try:
                    body = urllib.request.urlopen(url + 'linked.txt', timeout=5).read()
                except (urllib.error.HTTPError, urllib.error.URLError, OSError):
                    pass
        except (ValueError, OSError):
            pass
    assert SENTINEL.encode() not in body


if __name__ == '__main__':
    test_linked_host_file_is_not_served()
    print('PASS linked host file is not served')
