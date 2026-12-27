package main

import (
	"context"
	"sync"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/go-rod/rod"
	"github.com/xpzouying/headless_browser"
	"github.com/xpzouying/xiaohongshu-mcp/xiaohongshu"
)

// Keep the verified QR browser available for the next status/search/detail.
// Rod still owns its temporary directory. No connection to a personal profile.
var tripSession struct {
	sync.Mutex
	current uint64
	state   string
	browser *headless_browser.Browser
	idle    *time.Timer
}

func closeTripBrowser(b *headless_browser.Browser) {
	if b != nil {
		defer func() { _ = recover() }()
		b.Close()
	}
}

func resetTripSession() uint64 {
	tripSession.Lock()
	tripSession.current++
	generation := tripSession.current
	prior := tripSession.browser
	tripSession.browser, tripSession.state = nil, ""
	if tripSession.idle != nil {
		tripSession.idle.Stop()
	}
	tripSession.Unlock()
	closeTripBrowser(prior)
	return generation
}

// Caller holds tripSession.Mutex. Invalidate stale timers when another read starts.
func scheduleTripClose() {
	if tripSession.idle != nil {
		tripSession.idle.Stop()
	}
	var timer *time.Timer
	timer = time.AfterFunc(10*time.Minute, func() {
		tripSession.Lock()
		if timer != tripSession.idle {
			tripSession.Unlock()
			return
		}
		prior := tripSession.browser
		tripSession.browser, tripSession.idle = nil, nil
		tripSession.Unlock()
		closeTripBrowser(prior)
	})
	tripSession.idle = timer
}

func tripReadPage() (*rod.Page, func()) {
	tripSession.Lock()
	if b := tripSession.browser; b != nil {
		var p *rod.Page
		func() { defer func() { _ = recover() }(); p = b.NewPage() }()
		if p != nil {
			if tripSession.idle != nil {
				tripSession.idle.Stop()
				tripSession.idle = nil
			}
			return p, func() {
				defer tripSession.Unlock()
				defer scheduleTripClose()
				_ = p.Close()
			}
		}
		tripSession.browser = nil
		closeTripBrowser(b)
	}
	tripSession.Unlock()
	b := newBrowser()
	defer func() {
		if v := recover(); v != nil {
			closeTripBrowser(b)
			panic(v)
		}
	}()
	p := b.NewPage()
	return p, func() { defer closeTripBrowser(b); _ = p.Close() }
}

func scanProgress(c *gin.Context) {
	tripSession.Lock()
	state := tripSession.state
	tripSession.Unlock()
	c.Header("Cache-Control", "no-store")
	respondSuccess(c, gin.H{"state": state}, "扫码进度")
}

func (s *XiaohongshuService) watchTripScan(generation uint64, page *rod.Page, b *headless_browser.Browser, timeout time.Duration) {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	seq := s.logins.start(cancel)
	go func() {
		keep := false
		outcome := "expired"
		defer s.logins.finish(seq)
		defer cancel()
		defer func() {
			if recover() != nil {
				outcome = "failed"
			}
			tripSession.Lock()
			if generation == tripSession.current {
				tripSession.state = outcome
			}
			tripSession.Unlock()
			if !keep {
				closeTripBrowser(b)
			}
		}()
		signed, reason := xiaohongshu.TripWatch(ctx, page)
		if !signed {
			outcome = reason
			return
		}
		tripSession.Lock()
		defer tripSession.Unlock()
		if generation != tripSession.current || ctx.Err() != nil {
			return
		}
		if saveCookies(page) != nil {
			outcome = "save_failed"
			return
		}
		tripSession.browser = b
		scheduleTripClose()
		keep, outcome = true, "confirmed"
	}()
}
