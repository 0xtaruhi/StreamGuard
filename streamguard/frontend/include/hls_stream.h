// Minimal hls::stream shim so StreamGuard can parse HLS C++ offline (without a
// full Vitis HLS install). It declares just enough of the hls::stream interface
// for the frontend's AST walk to resolve .read()/.write()/.empty()/.full() and
// the element type. For HLS-accurate parsing of a real design, point clang at
// the Vitis headers instead:  --clang-arg -I$XILINX_HLS/include
#ifndef STREAMGUARD_HLS_STREAM_H
#define STREAMGUARD_HLS_STREAM_H

namespace hls {

template <typename T, int DEPTH = 0>
class stream {
 public:
  stream() {}
  stream(const char *name) { (void)name; }

  T read();
  void read(T &value);
  bool read_nb(T &value);

  void write(const T &value);
  bool write_nb(const T &value);

  bool empty();
  bool full();
  T &front();
  T &back();
};

}  // namespace hls

#endif  // STREAMGUARD_HLS_STREAM_H
