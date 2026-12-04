"""Real FP32 dataflow operators; no counter-token substitution.

Generated loop bounds are literal integers so the current source frontend can
extract them without symbolic evaluation. Each source is used unchanged for
StreamGuard extraction, Vitis synthesis, and C/RTL co-simulation.
"""


def channels(kernel):
    return ("xa", "xb", "m", "ea", "eb", "s") if kernel == "softmax" else ("xa", "xb", "m", "s")


def design(kernel, n, ii, depths):
    if kernel not in ("softmax", "layernorm"):
        raise ValueError(kernel)
    load = f"""
static void load(const float input[{n}], hls::stream<float> &xa,
                 hls::stream<float> &xb) {{
  for (int i = 0; i < {n}; ++i) {{
#pragma HLS pipeline II={ii}
    float value = input[i];
    xa.write(value);
    xb.write(value);
  }}
}}
"""
    if kernel == "softmax":
        stages = f"""
static void maximum(hls::stream<float> &xa, hls::stream<float> &m) {{
  float value = -3.402823466e+38F;
  for (int i = 0; i < {n}; ++i) {{
#pragma HLS pipeline II={ii}
    float x = xa.read();
    value = x > value ? x : value;
  }}
  m.write(value);
}}

static void exponentiate(hls::stream<float> &m, hls::stream<float> &xb,
                         hls::stream<float> &ea, hls::stream<float> &eb) {{
  float max_value = m.read();
  for (int i = 0; i < {n}; ++i) {{
#pragma HLS pipeline II={ii}
    float x = xb.read();
    float e = expf(x - max_value);
    ea.write(e);
    eb.write(e);
  }}
}}

static void total(hls::stream<float> &ea, hls::stream<float> &s) {{
  float sum = 0.0f;
  for (int i = 0; i < {n}; ++i) {{
#pragma HLS pipeline II={ii}
    float e = ea.read();
    sum += e;
  }}
  s.write(sum);
}}

static void normalize(hls::stream<float> &s, hls::stream<float> &eb,
                      float output[{n}]) {{
  float denom = s.read();
  float reciprocal = 1.0f / denom;
  for (int i = 0; i < {n}; ++i) {{
#pragma HLS pipeline II={ii}
    float e = eb.read();
    output[i] = e * reciprocal;
  }}
}}
"""
        calls = "  load(input, xa, xb);\n  maximum(xa, m);\n  exponentiate(m, xb, ea, eb);\n  total(ea, s);\n  normalize(s, eb, output);"
    else:
        stages = f"""
static void statistics(hls::stream<float> &xa, hls::stream<float> &m,
                       hls::stream<float> &s) {{
  float values[{n}];
  float sum = 0.0f;
  for (int i = 0; i < {n}; ++i) {{
#pragma HLS pipeline II={ii}
    float x = xa.read();
    values[i] = x;
    sum += x;
  }}
  float mean = sum / {float(n)}f;
  float squared = 0.0f;
  for (int i = 0; i < {n}; ++i) {{
#pragma HLS pipeline II={ii}
    float delta = values[i] - mean;
    squared += delta * delta;
  }}
  float inv_std = 1.0f / sqrtf(squared / {float(n)}f + 1.0e-5f);
  m.write(mean);
  s.write(inv_std);
}}

static void normalize(hls::stream<float> &m, hls::stream<float> &s,
                      hls::stream<float> &xb, float output[{n}]) {{
  float mean = m.read();
  float inv_std = s.read();
  for (int i = 0; i < {n}; ++i) {{
#pragma HLS pipeline II={ii}
    float x = xb.read();
    output[i] = (x - mean) * inv_std;
  }}
}}
"""
        calls = "  load(input, xa, xb);\n  statistics(xa, m, s);\n  normalize(m, s, xb, output);"
    declarations = "\n".join(f"  hls::stream<float> {c};\n#pragma HLS stream variable={c} depth={depths[c]}" for c in channels(kernel))
    return '#include "hls_stream.h"\n#include <math.h>\n' + load + stages + f"""
void top(const float input[{n}], float output[{n}]) {{
#pragma HLS dataflow
{declarations}
{calls}
}}
"""


def testbench(kernel, n, single=False):
    # An independent double-precision mathematical reference, not a second
    # invocation of the HLS implementation. Eight complete top transactions.
    reference = (f"""
    double maximum = -1e300;
    for (int i = 0; i < {n}; ++i) maximum = std::fmax(maximum, input[i]);
    double total = 0.0;
    for (int i = 0; i < {n}; ++i) {{
      expected[i] = std::exp(double(input[i]) - maximum);
      total += expected[i];
    }}
    for (int i = 0; i < {n}; ++i) expected[i] /= total;
""" if kernel == "softmax" else f"""
    double mean = 0.0;
    for (int i = 0; i < {n}; ++i) mean += input[i];
    mean /= {n};
    double variance = 0.0;
    for (int i = 0; i < {n}; ++i) {{
      double d = double(input[i]) - mean;
      variance += d * d;
    }}
    double inv_std = 1.0 / std::sqrt(variance / {n} + 1e-5);
    for (int i = 0; i < {n}; ++i) expected[i] = (input[i] - mean) * inv_std;
""")
    tolerance = "2e-5" if kernel == "softmax" else "2e-3"
    return f"""#include <cmath>
#include <cstdio>
#include <cstdint>
void top(const float input[{n}], float output[{n}]);

int main() {{
  float input[{n}], output[{n}];
  double expected[{n}], max_error = 0.0;
  std::uint32_t state = 7;
  for (int test = {4 if single else 0}; test < {5 if single else 8}; ++test) {{
    for (int i = 0; i < {n}; ++i) {{
      state = 1664525u * state + 1013904223u;
      float x = (float((state >> 16) & 65535u) / 65535.0f - 0.5f) * 12.0f;
      if (test == 0) x = 0.0f;
      if (test == 1) x = 3.25f;
      if (test == 2) x = (i & 1) ? 4.0f : -4.0f;
      if (test == 3) x = float(i) / {n}.0f * 10.0f - 5.0f;
      if (test == 5) x = (i == {n // 2}) ? 20.0f : -20.0f;
      if (test == 6) x = -float(i % 17);
      if (test == 7) x = 1.0f + float(i % 7) * 0.001f;
      input[i] = x;
      output[i] = -12345.0f;
    }}
{reference}
    top(input, output);
    for (int i = 0; i < {n}; ++i) {{
      double error = std::fabs(double(output[i]) - expected[i]);
      max_error = std::fmax(max_error, error);
      if (!std::isfinite(output[i]) || error > {tolerance} * (1.0 + std::fabs(expected[i]))) {{
        std::fprintf(stderr, "NUMERICAL_FAIL test=%d i=%d got=%.9g ref=%.12g error=%.9g\\n", test, i, output[i], expected[i], error);
        return 1;
      }}
    }}
  }}
  std::printf("NUMERICAL_PASS vectors={1 if single else 8} max_abs_error=%.9g tolerance={tolerance}*(1+abs(ref))\\n", max_error);
  return 0;
}}
"""
