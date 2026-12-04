"""FP32 structure stress tests, not claimed to be full application benchmarks.

Cascade: sequential block-centering/leaky-ReLU modules, 4*K+1 FIFOs.
Bank: parallel block-centering/leaky-ReLU branches and ordered join, 5*K FIFOs.
Literal loops, SPSC, one invocation; no synthesis-time alternate algorithm.
"""
from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Spec:
    family: str
    modules: int
    n: int = 64
    ii: int = 16

    @property
    def name(self):
        return f"{self.family}_k{self.modules}_n{self.n}"

    @property
    def blocks(self):
        return [8, 16, 32, 64][:self.modules] if self.modules <= 4 else [8, 16, 32, 64] * (self.modules // 4)

    @property
    def channels(self):
        common = [f"{prefix}{i}" for i in range(self.modules) for prefix in ["a", "b", "m"]]
        if self.family == "cascade":
            return [f"p{i}" for i in range(self.modules+1)] + common
        return [f"{prefix}{i}" for i in range(self.modules) for prefix in ["x", "y"]] + common


SPECS = {s.name: s for s in [Spec("cascade", k) for k in [2, 4, 8, 16]] + [Spec("bank", k) for k in [2, 4, 8]]}


def design(spec, depths):
    assert set(depths) == set(spec.channels)
    n, k = spec.n, spec.modules
    chunks = ['#include "hls_stream.h"\n']
    calls = []
    if spec.family == "cascade":
        chunks.append(f"""static void source(const float input[{n}], hls::stream<float>& out) {{
#pragma HLS inline off
  for (int i=0; i<{n}; ++i) {{
#pragma HLS pipeline II=1
    out.write(input[i]);
  }}
}}
static void sink(hls::stream<float>& in, float output[{n}]) {{
#pragma HLS inline off
  for (int i=0; i<{n}; ++i) {{
#pragma HLS pipeline II=1
    output[i] = in.read();
  }}
}}
""")
        calls.append("  source(input, p0);")
    else:
        params = ", ".join(f"hls::stream<float>& x{i}" for i in range(k))
        writes = "\n".join(f"    x{i}.write(value);" for i in range(k))
        chunks.append(f"""static void source(const float input[{n}], {params}) {{
#pragma HLS inline off
  for (int i=0; i<{n}; ++i) {{
#pragma HLS pipeline II=1
    float value=input[i];
{writes}
  }}
}}
""")
        params = ", ".join(f"hls::stream<float>& y{i}" for i in range(k))
        reads = "\n".join(f"    float v{i}=y{i}.read();" for i in range(k))
        expr = "+".join(f"v{i}" for i in range(k))
        chunks.append(f"""static void join({params}, float output[{n}]) {{
#pragma HLS inline off
  for (int i=0; i<{n}; ++i) {{
#pragma HLS pipeline II=1
{reads}
    output[i]=({expr})/{float(k)}f;
  }}
}}
""")
        calls.append("  source(input, " + ", ".join(f"x{i}" for i in range(k)) + ");")
    for j, block in enumerate(spec.blocks):
        chunks.append(f"""static void fork_{j}(hls::stream<float>& in, hls::stream<float>& a, hls::stream<float>& b) {{
#pragma HLS inline off
  for (int i=0; i<{n}; ++i) {{
#pragma HLS pipeline II=1
    float value=in.read();
    a.write(value);
    b.write(value);
  }}
}}
static void mean_{j}(hls::stream<float>& a, hls::stream<float>& m) {{
#pragma HLS inline off
  for (int block=0; block<{n//block}; ++block) {{
    float sum=0.0f;
    for (int i=0; i<{block}; ++i) {{
#pragma HLS pipeline II={spec.ii}
      float value=a.read();
      sum+=value;
    }}
    m.write(sum/{float(block)}f);
  }}
}}
static void apply_{j}(hls::stream<float>& m, hls::stream<float>& b, hls::stream<float>& out) {{
#pragma HLS inline off
  for (int block=0; block<{n//block}; ++block) {{
    float mean=m.read();
    for (int i=0; i<{block}; ++i) {{
#pragma HLS pipeline II=1
      float value=b.read()-mean;
      out.write(value>0.0f ? value : value*0.25f);
    }}
  }}
}}
""")
        inp, out = (f"p{j}", f"p{j+1}") if spec.family == "cascade" else (f"x{j}", f"y{j}")
        calls += [f"  fork_{j}({inp}, a{j}, b{j});", f"  mean_{j}(a{j}, m{j});", f"  apply_{j}(m{j}, b{j}, {out});"]
    calls.append(f"  sink(p{k}, output);" if spec.family == "cascade" else "  join(" + ", ".join(f"y{i}" for i in range(k)) + ", output);")
    declarations = "\n".join(f"  hls::stream<float> {c};\n#pragma HLS stream variable={c} depth={depths[c]}" for c in spec.channels)
    chunks.append(f"void top(const float input[{n}], float output[{n}]) {{\n#pragma HLS dataflow\n{declarations}\n" + "\n".join(calls) + "\n}\n")
    return "\n".join(chunks)


def testbench(spec):
    n, k = spec.n, spec.modules
    steps = []
    if spec.family == "cascade":
        steps += [f"  for (int i=0; i<{n}; ++i) expected[i]=input[i];"]
        steps += [f"  reference(expected, temp, {n}, {b});\n  for (int i=0; i<{n}; ++i) expected[i]=temp[i];" for b in spec.blocks]
    else:
        steps += [f"  for (int i=0; i<{n}; ++i) expected[i]=0.0f;"]
        steps += [f"  reference(input, temp, {n}, {b});\n  for (int i=0; i<{n}; ++i) expected[i]+=temp[i];" for b in spec.blocks]
        steps += [f"  for (int i=0; i<{n}; ++i) expected[i]/={float(k)}f;"]
    return f"""#include <cmath>
#include <cstdio>
#include <cstdint>
void top(const float input[{n}], float output[{n}]);
static void reference(const float* input, float* output, int n, int block) {{
  for (int start=0; start<n; start+=block) {{
    double mean=0;
    for (int j=0; j<block; ++j) mean+=double(input[start+j]);
    mean/=block;
    for (int j=0; j<block; ++j) {{
      double x=double(input[start+j])-mean;
      output[start+j]=float(x>0.0 ? x : 0.25*x);
    }}
  }}
}}
int main() {{
  float input[{n}], output[{n}], expected[{n}], temp[{n}];
  uint32_t rng=7;
  for (int i=0; i<{n}; ++i) {{
    rng=1664525u*rng+1013904223u;
    input[i]=float(int(rng>>16)-32768)/8192.0f;
  }}
{chr(10).join(steps)}
  top(input, output);
  double error=0;
  for (int i=0; i<{n}; ++i) {{
    double diff=std::fabs(double(output[i])-double(expected[i]));
    if (!std::isfinite(output[i]) || diff>2e-4*(1+std::fabs(expected[i]))) {{
      std::printf("NUMERICAL_FAIL index=%d observed=%g expected=%g\\n",i,output[i],expected[i]);
      return 1;
    }}
    if (diff>error) error=diff;
  }}
  std::printf("NUMERICAL_PASS vectors=1 max_abs_error=%.9g tolerance=2e-4*(1+abs(ref))\\n",error);
  return 0;
}}
"""
