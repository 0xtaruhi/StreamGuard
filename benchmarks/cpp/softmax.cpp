// Softmax-style fan-out over 8 elements. 'load' duplicates the input to two
// paths; 'maxr' reduces one path to a scalar 'm'; 'expnorm' must read 'm' BEFORE
// consuming the second copy 'xb'. The dataflow graph is acyclic, yet shallow
// FIFOs deadlock: while expnorm waits for m, the xb copies pile up and block
// load, which starves maxr. StreamGuard sizes xb to hold the full vector.
#include "hls_stream.h"

void load(hls::stream<int> &in, hls::stream<int> &xa, hls::stream<int> &xb) {
  for (int i = 0; i < 8; i++) {
    int v = in.read();
    xa.write(v);
    xb.write(v);
  }
}

void maxr(hls::stream<int> &xa, hls::stream<int> &m) {
  int acc = 0;
  for (int i = 0; i < 8; i++) {
    int v = xa.read();
    acc = v > acc ? v : acc;
  }
  m.write(acc);
}

void expnorm(hls::stream<int> &m, hls::stream<int> &xb, hls::stream<int> &out) {
  int mm = m.read();
  for (int i = 0; i < 8; i++) {
    int v = xb.read();
    out.write(v - mm);
  }
}

void sink(hls::stream<int> &out, hls::stream<int> &result) {
  for (int i = 0; i < 8; i++) {
    int v = out.read();
    result.write(v);
  }
}

void top(hls::stream<int> &in, hls::stream<int> &result) {
#pragma HLS dataflow
  hls::stream<int> xa, xb, m, out;
  load(in, xa, xb);
  maxr(xa, m);
  expnorm(m, xb, out);
  sink(out, result);
}
