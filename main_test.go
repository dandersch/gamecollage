package main

import (
	"bytes"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestMomentHistory(t *testing.T) {
	h := handler("web")
	post := func(data []byte) *httptest.ResponseRecorder {
		r := httptest.NewRecorder()
		req := httptest.NewRequest("POST", "/moments", bytes.NewReader(data))
		req.Header.Set("Content-Type", "application/octet-stream")
		h.ServeHTTP(r, req)
		return r
	}
	get := func(id string) *httptest.ResponseRecorder {
		r := httptest.NewRecorder()
		h.ServeHTTP(r, httptest.NewRequest("GET", "/moments/"+id, nil))
		return r
	}
	data := make([]byte, 1024)
	if post(data).Code != 400 || post(nil).Code != 400 {
		t.Fatal("invalid saves must not be shared")
	}
	copy(data, "Game collage")
	copy(data[24:], "version 109")
	data[41], data[42], data[43], data[1023] = 1, 9, 1, 0x1d
	first := post(data).Body.String()
	if len(first) != 32 || post(data).Body.String() != first {
		t.Fatal("identical saves must share one link")
	}
	for i := 1; i < 128; i++ {
		data[49] = byte(i)
		if post(data).Code != 200 {
			t.Fatal("save failed")
		}
	}
	if get(first).Code != 200 {
		t.Fatal("first save evicted too soon")
	}
	data[49] = 128
	last := post(data).Body.String()
	if get(first).Code != 404 || !bytes.Equal(get(last).Body.Bytes(), data) {
		t.Fatal("expected only the oldest save to expire")
	}
}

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
