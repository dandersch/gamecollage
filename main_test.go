package main

import (
	"net/http/httptest"
	"strings"
	"testing"
)

func TestStaticHost(t *testing.T) {
	for _, path := range []string{"/", "/bridge.js", "/doom.html", "/neverball.html", "/quake.html", "/diablo.html", "/diablo-worker.js", "/n64.html", "/n64-adapter.js", "/n64-games.js"} {
		r := httptest.NewRecorder()
		handler("web").ServeHTTP(r, httptest.NewRequest("GET", path, nil))
		if r.Code != 200 {
			t.Errorf("%s: status %d", path, r.Code)
		}
		if path == "/bridge.js" && !strings.Contains(r.Header().Get("Content-Type"), "javascript") {
			t.Error("incorrect JavaScript MIME type")
		}
	}
	r := httptest.NewRecorder()
	handler("web").ServeHTTP(r, httptest.NewRequest("GET", "/missing", nil))
	if r.Code != 404 {
		t.Fatal("missing files must return 404, not app HTML")
	}
}
