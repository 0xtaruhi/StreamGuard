// Acyclic streaming pipeline over 8 elements. External in/out streams connect to
// the environment (never block); internal FIFOs a, b, c connect the stages.
// Deadlock-free at depth 1.
#include "hls_stream.h"
#include "ap_int.h"

void load(hls::stream<ap_uint<16> > &in, hls::stream<ap_uint<16> > &a) {
  for (int i = 0; i < 8; i++) {
    ap_uint<16> v = in.read();
    a.write(v);
  }
}

void scale(hls::stream<ap_uint<16> > &a, hls::stream<ap_uint<16> > &b) {
  for (int i = 0; i < 8; i++) {
    ap_uint<16> v = a.read();
    b.write(v + 1);
  }
}

void clamp(hls::stream<ap_uint<16> > &b, hls::stream<ap_uint<16> > &c) {
  for (int i = 0; i < 8; i++) {
    ap_uint<16> v = b.read();
    c.write(v);
  }
}

void store(hls::stream<ap_uint<16> > &c, hls::stream<ap_uint<16> > &out) {
  for (int i = 0; i < 8; i++) {
    ap_uint<16> v = c.read();
    out.write(v);
  }
}

void top(hls::stream<ap_uint<16> > &in, hls::stream<ap_uint<16> > &out) {
#pragma HLS DATAFLOW
  hls::stream<ap_uint<16> > a, b, c;
  load(in, a);
  scale(a, b);
  clamp(b, c);
  store(c, out);
}
