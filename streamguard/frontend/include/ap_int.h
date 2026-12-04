// Minimal arbitrary-precision integer shim so StreamGuard can parse HLS C++
// offline. Declares ap_int/ap_uint (and ap_fixed) with just enough surface for
// the frontend to recognize the types and their bit widths. For bit-accurate
// semantics, point clang at the real Vitis headers instead.
#ifndef STREAMGUARD_AP_INT_H
#define STREAMGUARD_AP_INT_H

template <int W>
struct ap_int {
  ap_int() {}
  ap_int(long long v) { (void)v; }
  operator long long() const { return 0; }
  ap_int operator+(const ap_int &o) const { (void)o; return *this; }
  ap_int operator-(const ap_int &o) const { (void)o; return *this; }
  ap_int operator+(int o) const { (void)o; return *this; }
  ap_int operator-(int o) const { (void)o; return *this; }
};

template <int W>
struct ap_uint {
  ap_uint() {}
  ap_uint(unsigned long long v) { (void)v; }
  operator unsigned long long() const { return 0; }
  ap_uint operator+(const ap_uint &o) const { (void)o; return *this; }
  ap_uint operator-(const ap_uint &o) const { (void)o; return *this; }
  ap_uint operator+(int o) const { (void)o; return *this; }
  ap_uint operator-(int o) const { (void)o; return *this; }
};

template <int W, int I>
struct ap_fixed {
  ap_fixed() {}
  ap_fixed(double v) { (void)v; }
  operator double() const { return 0; }
};

template <int W, int I>
struct ap_ufixed {
  ap_ufixed() {}
  ap_ufixed(double v) { (void)v; }
  operator double() const { return 0; }
};

#endif  // STREAMGUARD_AP_INT_H
