// Section-3 motivating example as Vitis-style HLS C++.
// Two stages bursting 4 writes before a read, cross-coupled -> deadlocks unless
// each FIFO is deep enough (depth >= 4). StreamGuard extracts this directly.
#include "hls_stream.h"

void A(hls::stream<int> &x, hls::stream<int> &y) {
  for (int i = 0; i < 4; i++) x.write(i);
  int v = y.read();
  (void)v;
}

void B(hls::stream<int> &y, hls::stream<int> &x) {
  for (int i = 0; i < 4; i++) y.write(i);
  int v = x.read();
  (void)v;
}

void top(hls::stream<int> &in, hls::stream<int> &out) {
#pragma HLS dataflow
  hls::stream<int> s1, s2;
  A(s1, s2);
  B(s2, s1);
  (void)in;
  (void)out;
}
