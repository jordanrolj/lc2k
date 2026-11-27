// Fixed-size, fully unrolled freestanding uint32_t dot product.
#include <stdint.h>

uint32_t data[8];

uint32_t kernel(void) {
  uint32_t total = 0;
#pragma clang loop unroll(full)
  for (unsigned i = 0; i < 4; ++i)
    total += data[i] * data[i + 4];
  return total;
}
