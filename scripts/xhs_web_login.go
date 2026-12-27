// Built into the local MCP. The isolated Chrome profile belongs only to TripSketch.
package main

import (
    "errors"
    "net/url"
    "os"
    "path/filepath"
    "sync"
    "time"

    "github.com/gin-gonic/gin"
    "github.com/go-rod/rod"
    "github.com/go-rod/rod/lib/launcher"
    "github.com/go-rod/rod/lib/proto"
    "github.com/go-rod/rod/lib/launcher/flags"
    "github.com/xpzouying/xiaohongshu-mcp/xiaohongshu"
)

var web struct {
    sync.Mutex
    browser *rod.Browser
    selected bool
}

func officialPage(p *rod.Page) bool {
    info, err := p.Timeout(2*time.Second).Info()
    if err != nil { return false }
    u, err := url.Parse(info.URL)
    return err == nil && u.Scheme == "https" && (u.Hostname()=="www.xiaohongshu.com" || u.Hostname()=="www.rednote.com")
}

func webPages() rod.Pages {
    if web.browser == nil {return nil}
    pages, err := web.browser.Pages()
    if err != nil {web.browser = nil; return nil}
    return pages
}

func openWebLogin(c *gin.Context) {
    web.Lock()
    defer web.Unlock()
    for _, p := range webPages() {
        if officialPage(p) {
            if _, err := p.Activate(); err == nil {
                web.selected = true
                respondSuccess(c, gin.H{"opened":true}, "已切换至专用窗口")
                return
            }
        }
    }
    if web.browser == nil {
        exe := os.Getenv("TRIPSKETCH_CHROME")
        if exe == "" {respondError(c,503,"NO_CHROME","未找到 Chrome",nil);return}
        base, err := os.Executable()
        if err != nil {respondError(c,503,"PROFILE_ERROR","无法确定专用目录",nil);return}
        dir := filepath.Join(filepath.Dir(base),"web-profile")
        // Never call launcher.Cleanup on this persistent, app-specific profile.
        l := launcher.New().Bin(exe).Leakless(false).Headless(false).NoSandbox(false).UserDataDir(dir)
        for _, flag := range []string{"disable-features","disable-site-isolation-trials","disable-client-side-phishing-detection","disable-popup-blocking","use-mock-keychain","disable-background-networking"} {
            l.Delete(flags.Flag(flag))
        }
        l.Set("disable-sync").Set("disable-background-mode")
        endpoint, err := l.Launch()
        if err != nil {respondError(c,503,"START_FAILED","请先关闭旅绘专用 Chrome 窗口后重试",nil);return}
        b := rod.New().ControlURL(endpoint)
        if err = b.Connect(); err != nil {respondError(c,503,"CONNECT_FAILED","无法连接专用窗口",nil);return}
        web.browser = b
    }
    p, err := web.browser.Page(proto.TargetCreateTarget{URL:"https://www.rednote.com/login"})
    if err != nil {respondError(c,503,"PAGE_ERROR","登录页面未打开",nil);return}
    web.selected = true
    _, _ = p.Activate()
    respondSuccess(c,gin.H{"opened":true},"请在官网完成登录")
}

func webStatus(c *gin.Context) {
    web.Lock()
    defer web.Unlock()
    pages := webPages()
    ok := false
    for _, p := range pages {
        if officialPage(p) && xiaohongshu.TripSketchSignedIn(p) {ok=true;break}
    }
    respondSuccess(c,gin.H{"selected":web.selected,"active":len(pages)>0,"is_logged_in":ok},"浏览器状态")
}

// Only the existing read-only search and detail operations share this window.
func readPage() (*rod.Page,func(),error) {
    web.Lock()
    defer web.Unlock()
    if !web.selected {
        b := newBrowser()
        p := b.NewPage()
        return p,func(){defer b.Close();_ = p.Close()},nil
    }
    if len(webPages()) == 0 {return nil,nil,errors.New("login required: open TripSketch Chrome")}
    p,err := web.browser.Page(proto.TargetCreateTarget{Background:true})
    if err!=nil {return nil,nil,err}
    return p,func(){_ = p.Close()},nil
}

func selectQR() {
    web.Lock()
    defer web.Unlock()
    web.selected=false
}
