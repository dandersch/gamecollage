package main

import (
	"flag"
	"log"
	"net/http"
	"os"
	"time"
)

func handler(dir string) http.Handler {
	files := http.FileServer(http.Dir(dir))
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// Keep the review widget in the host, not inside game canvases.
		if r.URL.Path != "/" && r.URL.Path != "/index.html" {
			w.Header().Set("x-amp-review-widget", "off")
		}
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cache-Control", "no-cache")
		files.ServeHTTP(w, r)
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
