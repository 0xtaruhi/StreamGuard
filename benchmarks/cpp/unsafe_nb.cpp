// Demonstrates StreamGuard's handling of patterns outside the analyzable class:
// a non-blocking read guarded by empty(). The frontend records these as notes
// (reduced-confidence) rather than silently modeling them as blocking ops.
#include "hls_stream.h"

void producer(hls::stream<int> &out) {
  for (int i = 0; i < 8; i++) out.write(i);
}

void consumer(hls::stream<int> &in, hls::stream<int> &sink) {
  for (int i = 0; i < 8; i++) {
    if (!in.empty()) {        // <-- empty() control: unsafe / not modeled
      int v;
      in.read_nb(v);          // <-- non-blocking read: approximated
      sink.write(v);
    }
  }
}

void top(hls::stream<int> &out_ext) {
#pragma HLS dataflow
  hls::stream<int> s;
  producer(s);
  consumer(s, out_ext);
}
