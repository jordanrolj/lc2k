target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"
define i32 @kernel(i32 %x) {
  %r = xor i32 %x, -1
  ret i32 %r
}
