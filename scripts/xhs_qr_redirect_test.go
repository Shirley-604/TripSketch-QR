package xiaohongshu

import (
	"net/url"
	"testing"
	"time"
)

func TestQRRedirect(t *testing.T) {
	var redirect qrRedirect
	now := time.Now()
	const fail = "https://www.xiaohongshu.com/website-login/error?error_code="
	for _, c := range []struct {
		seconds int
		address string
		wait    bool
		failure string
	}{
		{0, fail + "123456", true, ""},
		{2, "https://www.rednote.com/login", false, ""},
		{6, fail + "123456", true, ""},
		{11, fail + "123456&token=private", false, "xhs_login_page_error:123456"},
		{12, fail + "private", false, "xhs_login_page_error"},
		{13, "https://www.xiaohongshu.com/explore", false, ""},
		{14, fail + "300011", false, "xhs_login_page_300011"},
		{15, "https://example.org/login", true, ""},
	} {
		u, err := url.Parse(c.address)
		if err != nil {
			t.Fatal(err)
		}
		wait, failure := redirect.observe(u, now.Add(time.Duration(c.seconds)*time.Second))
		if wait != c.wait || failure != c.failure {
			t.Fatalf("at %ds got wait=%v error=%q", c.seconds, wait, failure)
		}
	}
}
