target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"
define i32 @kernel(i32 %x) {
  %r = mul i32 %x, 10
  ret i32 %r
}
