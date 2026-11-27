// Fixed-size, fully unrolled freestanding uint32_t masked update.
#include <stdint.h>

uint32_t data[13];

uint32_t kernel(void) {
  uint32_t total = 0;
#pragma clang loop unroll(full)
  for (unsigned i = 0; i < 4; ++i) {
    uint32_t mask = data[i + 8];
    uint32_t updated = (data[i] & ~mask) | (data[i + 4] & mask);
    data[i] = updated;
    total += updated;
  }
  return total;
}
