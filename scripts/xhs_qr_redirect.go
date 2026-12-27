package xiaohongshu

import (
	"net/url"
	"regexp"
	"time"
)

// Only observe the existing page. Never reload it or follow an error redirect ourselves.
type qrRedirect struct {
	firstError time.Time
}

var qrErrorCode = regexp.MustCompile("^-?[0-9]{1,8}$")

func (r *qrRedirect) observe(u *url.URL, now time.Time) (wait bool, failure string) {
	if u.Scheme != "https" || (u.Hostname() != "www.xiaohongshu.com" && u.Hostname() != "www.rednote.com") {
		return true, ""
	}
	if u.Path != "/website-login/error" {
		r.firstError = time.Time{}
		return false, ""
	}
	code := u.Query().Get("error_code")
	if code == "300011" {
		return false, "xhs_login_page_300011"
	}
	if r.firstError.IsZero() {
		r.firstError = now
	}
	if now.Sub(r.firstError) < 5*time.Second {
		return true, ""
	}
	if qrErrorCode.MatchString(code) {
		return false, "xhs_login_page_error:" + code
	}
	return false, "xhs_login_page_error"
}
