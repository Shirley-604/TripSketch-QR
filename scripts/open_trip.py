import time
import webbrowser
import urllib.request

url = 'http://127.0.0.1:5173/'
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(60):
    try:
        with client.open(url, timeout=2) as page:
            if b'TripSketch' in page.read():
                print(url)
                webbrowser.open(url)
                break
    except OSError:
        pass
    time.sleep(1)
else:
    raise SystemExit('Check the frontend on port 5173 and retry START.cmd.')
