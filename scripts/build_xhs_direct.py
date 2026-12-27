"""Rebuild the Windows direct launcher from the extracted v2.7.4 source and vendor tree."""
from pathlib import Path
import os
import subprocess
from zipfile import ZipFile

local = Path(__file__).resolve().parents[1] / ".local"
src = local / "xhs-source" / "xiaohongshu-mcp-2.7.4"
tools = local / "go-toolchain"
go = tools / "go/bin/go.exe"
target = local / "xiaohongshu/xiaohongshu-mcp-direct.exe"
staged = target.with_suffix(".next.exe")


def patch(path, before, after):
    text = path.read_text(encoding="utf-8")
    if after in text:
        return
    if text.count(before) != 1:
        raise RuntimeError(f"Unexpected v2.7.4 source: {path}")
    path.write_text(text.replace(before, after), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    patch(src / "vendor/github.com/xpzouying/headless_browser/headless_browser.go",
          "l := launcher.New().", "l := launcher.New().Leakless(false).")
    patch(src / "vendor/github.com/xpzouying/headless_browser/headless_browser.go",
          'Set("--no-sandbox")', 'NoSandbox(false)')
    # Rod normally applies a Mac laptop preset to every new page, including popups.
    patch(src / "vendor/github.com/xpzouying/headless_browser/headless_browser.go",
          "browser := rod.New().", "browser := rod.New().NoDefaultDevice().")
    patch(src / "vendor/github.com/xpzouying/headless_browser/headless_browser.go",
          "NoSandbox(false)\n", """NoSandbox(false)
    // Keep Chrome's default isolation, phishing protection and popup restrictions.
    for _, name := range []string{"disable-features", "disable-site-isolation-trials", "disable-client-side-phishing-detection", "disable-popup-blocking", "use-mock-keychain"} {
        l.Delete(flags.Flag(name))
    }
""")
    login = src / "xiaohongshu/login.go"
    for name in ("xhs_qr_redirect.go", "xhs_qr_redirect_test.go"):
        (login.parent / name).write_bytes(Path(__file__).with_name(name).read_bytes())
    with ZipFile(src.parent / "source.zip") as archive:
        for name in ("xiaohongshu/login.go", "service.go", "routes.go",
                     "browser/browser.go", "browser/browser_download.go"):
            (src / name).write_bytes(archive.read(src.name + "/" + name))
    # Retire the generated visible-window handler from older local builds.
    web = src / "tripsketch_web.go"
    if web.exists() and web.read_text(encoding="utf-8").startswith("// Built into the local MCP."):
        web.rename(web.with_suffix(".go.disabled"))
    (src / "tripsketch_session.go").write_bytes(Path(__file__).with_name("xhs_session.go").read_bytes())
    patch(src / "routes.go", 'api.GET("/login/status", appServer.checkLoginStatusHandler)',
          'api.GET("/login/status", appServer.checkLoginStatusHandler)\n\t\tapi.GET("/login/scan", scanProgress)')
    patch(src / "main.go", 'appServer := NewAppServer(xiaohongshuService, token)',
          'appServer := NewAppServer(xiaohongshuService, token)\n\tdefer resetTripSession()')
    service = src / "service.go"
    code = service.read_text(encoding="utf-8")
    for method in ("CheckLoginStatus", "SearchFeeds", "GetFeedDetailWithConfig"):
        start = code.index("func (s *XiaohongshuService) " + method + "(")
        begin = code.index("\tb := newBrowser()", start)
        end = code.index("\tdefer page.Close()", begin) + len("\tdefer page.Close()")
        assert end-start < 450
        code = code[:begin] + "\tpage, release := tripReadPage()\n\tdefer release()" + code[end:]
    start = code.index("// waitScanInBackground")
    code = code[:start] + code[code.index("// PublishContent",start):]
    code = code.replace('DeleteCookies(ctx context.Context) error {',
        'DeleteCookies(ctx context.Context) error {\n\ts.logins.start(nil)\n\tresetTripSession()')
    code = code.replace('GetLoginQrcode(ctx context.Context) (*LoginQrcodeResponse, error) {',
        'GetLoginQrcode(ctx context.Context) (*LoginQrcodeResponse, error) {\n\ts.logins.start(nil)\n\tgeneration := resetTripSession()')
    code = code.replace("s.waitScanInBackground(loginAction, page, b.Close, timeout)",
                        "s.watchTripScan(generation, page, b, timeout)")
    service.write_text(code, encoding="utf-8", newline="\n")
    browser = src / "browser/browser.go"
    code = browser.read_text(encoding="utf-8")
    start = code.index("\t// 只用内置浏览器")
    end = code.index("\t// 加载 cookies", start)
    code = code[:start] + """    binPath, err := EnsureBrowser()
    if err != nil { panic(fmt.Sprintf("浏览器不可用: %v", err)) }
    opts := []headless_browser.Option{
        headless_browser.WithHeadless(true),
        headless_browser.WithChromeBinPath(binPath),
        headless_browser.WithStealthJS(false),
    }
    if cfg.proxy != "" {
        opts = append(opts, headless_browser.WithProxy(cfg.proxy))
    }

""" + code[end:]
    browser.write_text(code, encoding="utf-8", newline="\n")
    download = src / "browser/browser_download.go"
    entry = "func EnsureBrowser() (string, error) {"
    patch(download, entry, entry + """
    if runtime.GOOS == "windows" {
        path := os.Getenv("TRIPSKETCH_CHROME")
        if info, err := os.Stat(path); err != nil || !filepath.IsAbs(path) || info.IsDir() {
            return "", fmt.Errorf("未找到本机 Chrome，请通过旅绘启动小红书服务")
        }
        return path, nil
    }""")
    patch(login, '"encoding/json"', '"encoding/json"\n\t"net/url"')
    # Recheck after navigation. A single long Element call may outlive the login document.
    text = login.read_text(encoding="utf-8")
    start = text.index("func (a *LoginAction) CheckLoginStatus")
    end = text.index("// CurrentUser", start)
    text = text[:start] + r'''func signedIn(page *rod.Page) bool {
    pp := page.Timeout(3*time.Second)
    info, err := pp.Info()
    if err != nil {return false}
    u, err := url.Parse(info.URL)
    if err != nil || u.Scheme != "https" || (u.Hostname()!="www.rednote.com" && u.Hostname()!="www.xiaohongshu.com") {return false}
    result, err := pp.Eval(`() => {
        const visible = e => e && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
        if (visible(document.querySelector('#login-btn')) || location.pathname.includes('website-login/error')) return false;
        const user = window.__INITIAL_STATE__?.user?.userInfo;
        const self = user?.value ?? user?._value ?? user;
        if (self?.guest === false && (self.userId || self.user_id)) return true;
        const nav = document.querySelectorAll('a, nav [role="button"], .side-bar li, .sidebar li, [role="navigation"] li, #user-sidebar, #user-btn, ul:has(a[href="/trends"]) li');
        return Array.from(nav).some(el => visible(el) &&
            /^(我|我的|个人主页|我的主页|Me|My profile|Profile)$/i.test((el.innerText || '').trim()) &&
            (el.closest("nav,aside,.sidebar,.side-bar,[role=navigation],#user-sidebar,#user-btn,ul:has(a[href='/trends'])") ||
             el.matches("a[href*='/user/profile/'],a[href='/me']")));
    }`)
    if err == nil && result.Value.Bool() {return true}
    ok, el, err := pp.Has(".main-container .user .link-wrapper .channel")
    if err != nil || !ok {return false}
    visible, err := el.Visible()
    return err == nil && visible
}

func (a *LoginAction) CheckLoginStatus(ctx context.Context) (bool, error) {
    pp := a.page.Context(ctx).Timeout(50*time.Second)
    if err := pp.Navigate("https://www.xiaohongshu.com/explore"); err != nil {return false, err}
    // The response can redirect before the original document finishes loading.
    check, cancel := context.WithTimeout(ctx, 15*time.Second)
    defer cancel()
    return a.WaitForLogin(check), nil
}

''' + text[end:]
    text = text.replace('if exists, _, _ := pp.Has(".main-container .user .link-wrapper .channel"); exists {',
                        'if signedIn(pp) {')
    text = text[:text.index("func (a *LoginAction) WaitForLogin")] + '''func (a *LoginAction) WaitForLogin(ctx context.Context) bool {
    ticker := time.NewTicker(time.Second)
    defer ticker.Stop()
    for {
        select {
        case <-ctx.Done():
            return false
        case <-ticker.C:
            // OAuth redirects may open a new tab in this isolated browser.
            pages, err := a.page.Browser().Context(ctx).Pages()
            if err != nil { return false }
            for _, page := range pages {
                if signedIn(page.Context(ctx)) { return true }
            }
        }
    }
}
'''
    # The explore page redirects while Rod is waiting for the old document.
    # Let the bounded QR loop below check the new document instead.
    qr = text.index("func (a *LoginAction) FetchQrcodeImage")
    text = text[:qr] + text[qr:].replace('pp.MustNavigate("https://www.xiaohongshu.com/explore").MustWaitLoad()',
          '''if err := pp.Timeout(30*time.Second).Navigate("https://www.xiaohongshu.com/explore"); err != nil {
        return "", false, errors.New("xhs_qr_unavailable")
    }''', 1)
    login.write_text(text, encoding="utf-8", newline="\n")
    # Do not log redirect URLs, account identifiers, or the QR image.
    patch(login, '''src, err := pp.MustElement(".login-container .qrcode-img").Attribute("src")''',
          '''var img *rod.Element
	press := func(btn *rod.Element) bool {
		_, err := btn.Timeout(4*time.Second).Eval("() => this.click()")
		return err == nil
	}
	var redirect qrRedirect
	opened, chosen, switched, declined := false, false, false, false
	for deadline := time.Now().Add(45 * time.Second); time.Now().Before(deadline); time.Sleep(500*time.Millisecond) {
		if ctx.Err() != nil { return "", false, ctx.Err() }
		info, err := pp.Info()
		if err != nil { continue }
		u, err := url.Parse(info.URL)
		if err != nil { continue }
		wait, failure := redirect.observe(u, time.Now())
		if failure != "" {
			println("TripSketch:", failure)
			return "", false, errors.New(failure)
		}
		if wait { continue }
		if u.Hostname() == "www.rednote.com" && u.Scheme == "https" {
			if !opened && (u.Path == "/" || u.Path == "/explore") {
				if ok, _, _ := pp.Has("#login-btn, a[href='/login']"); ok {
					println("TripSketch: opening Rednote login")
					opened = true
					if pp.Navigate("https://www.rednote.com/login") != nil { break }
					time.Sleep(1 * time.Second)
					continue
				}
			}
			if u.Path == "/login" {
				if ok, btn, _ := pp.HasR("button.cookie-banner__btn--secondary", "Decline optional cookies|拒绝可选"); ok && !declined {
					if visible, _ := btn.Visible(); visible {
						declined = true
						press(btn)
						time.Sleep(500 * time.Millisecond)
						continue
					}
				}
				if !chosen {
					if ok, btn, _ := pp.HasR("button.xhs-third-party-login-button", "扫码登录|QR [Cc]ode|[Pp]hone number"); ok {
						println("TripSketch: selecting QR login method")
						chosen = press(btn)
						continue
					}
				}
				if !switched {
					if ok, btn, _ := pp.Has("#xhs-login-qr-tab"); ok {
						println("TripSketch: switching to QR tab")
						switched = press(btn)
						continue
					}
				}
			}
		}
		found, el, err := pp.Has(".login-container .qrcode-img[src]:not([src='']), #xhs-login-qr-panel .qrcode-img[src]:not([src=''])")
		if err != nil { continue }
		if found {
			if visible, _ := el.Visible(); visible {
				ready, err := el.Eval("() => this.complete && this.naturalWidth > 0 && this.src.startsWith('data:image/')")
				if err != nil || !ready.Value.Bool() { continue }
				img = el
				break
			}
		}
	}
	if img == nil {
		if info, err := pp.Info(); err == nil {
			if u, err := url.Parse(info.URL); err == nil {
				println("TripSketch: rednote, home, login, explore", u.Hostname()=="www.rednote.com", u.Path=="/", u.Path=="/login", u.Path=="/explore")
				if u.Scheme == "https" && u.Hostname() == "www.rednote.com" && u.Path == "/login" {
					return "", false, errors.New("xhs_qr_unavailable")
				}
			}
		}
		return "", false, errors.New("xhs_qr_unavailable")
	}
	src, err := img.Attribute("src")''')
    with login.open("a",encoding="utf-8") as out:
        out.write('''
// Observe the existing QR page after a scan. Do not submit or retry verification.
func TripWatch(ctx context.Context, page *rod.Page) (bool, string) {
    tick := time.NewTicker(time.Second)
    defer tick.Stop()
    var redirect qrRedirect
    for {
        select {
        case <-ctx.Done(): return false, "expired"
        case <-tick.C:
            pages,err:=page.Browser().Context(ctx).Pages()
            if err!=nil || len(pages)==0 {return false,"closed"}
            for _,p:=range pages {
                if signedIn(p.Context(ctx)) {return true,"confirmed"}
                info,err:=p.Context(ctx).Info()
                if err!=nil {continue}
                u,err:=url.Parse(info.URL)
                if err!=nil || u.Path!="/website-login/error" {continue}
                _,failure:=redirect.observe(u,time.Now())
                if failure=="xhs_login_page_error:300012" {return false,"network_restricted"}
                if failure!="" {return false,"rejected"}
            }
        }
    }
}
''')
    subprocess.run([tools / "go/bin/gofmt.exe", "-w", login, browser, download, service,
                    src / "tripsketch_session.go"], check=True)
    env = dict(os.environ, GOPATH=str(tools / "gopath"), GOCACHE=str(tools / "gocache"),
               CGO_ENABLED="0", GOTOOLCHAIN="local", GOENV="off", GOPROXY="off")
    subprocess.run([go, "build", "-mod=vendor", "-p", "4", "-trimpath",
                    "-ldflags", "-X main.version=v2.7.4-local-direct", "-o", staged, "."],
                   env=env, cwd=src, check=True)
    if os.environ.get("TRIPSKETCH_STAGE_ONLY") != "1":
        os.replace(staged, target)
