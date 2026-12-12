package main

import (
	"crypto/sha256"
	"encoding/hex"
	"flag"
	"io"
	"log"
	"net/http"
	"os"
	"sync"
	"time"
)

func handler(dir string) http.Handler {
	mux := http.NewServeMux()
	mux.Handle("/", http.FileServer(http.Dir(dir)))
	// Keep a bounded, session-only history outside the static file tree.
	var mu sync.Mutex
	saves := make(map[string][]byte)
	var order []string
	mux.HandleFunc("POST /moments", func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Content-Type") != "application/octet-stream" {
			http.Error(w, "expected a binary save", http.StatusUnsupportedMediaType)
			return
		}
		data, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 512<<10))
		// Chocolate Doom v1.9 single-player shareware header and end marker.
		if err != nil || len(data) < 1024 || string(data[:12]) != "Game collage" ||
			string(data[24:36]) != "version 109\x00" || data[40] > 4 || data[41] != 1 ||
			data[42] < 1 || data[42] > 9 || string(data[43:47]) != "\x01\x00\x00\x00" || data[len(data)-1] != 0x1d {
			http.Error(w, "invalid Doom moment", http.StatusBadRequest)
			return
		}
		digest := sha256.Sum256(data)
		id := hex.EncodeToString(digest[:16])
		mu.Lock()
		if saves[id] == nil {
			if len(order) == 128 {
				delete(saves, order[0])
				order = order[1:]
			}
			order = append(order, id)
			saves[id] = data
		}
		mu.Unlock()
		w.Write([]byte(id))
	})
	mux.HandleFunc("GET /moments/{id}", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		data := saves[r.PathValue("id")]
		mu.Unlock()
		if data == nil {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/octet-stream")
		w.Write(data)
	})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// Keep the review widget in the host, not inside game canvases.
		if r.URL.Path != "/" && r.URL.Path != "/index.html" {
			w.Header().Set("x-amp-review-widget", "off")
		}
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cache-Control", "no-cache")
		mux.ServeHTTP(w, r)
	})
}

func main() {
	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}
	addr := flag.String("addr", ":"+port, "listen address")
	dir := flag.String("dir", "web", "static files directory")
	flag.Parse()
	srv := &http.Server{Addr: *addr, Handler: handler(*dir), ReadHeaderTimeout: 5 * time.Second}
	log.Printf("Game collage listening on %s", *addr)
	log.Fatal(srv.ListenAndServe())
}
