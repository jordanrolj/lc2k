target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"
define i32 @kernel(i32 %x, i32 %y, i32 %z) {
  %product = mul i32 %x, %y
  %a = add i32 %product, %x
  %b = add i32 %a, %y
  %r = add i32 %b, %z
  ret i32 %r
}
