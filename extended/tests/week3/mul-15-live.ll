target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"
define i32 @kernel(i32 %x) {
  %product = mul i32 %x, 15
  %bits = or i32 %product, %x
  %result = xor i32 %bits, -1
  ret i32 %result
}
