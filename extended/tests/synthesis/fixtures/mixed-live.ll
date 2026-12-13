target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"
define i32 @kernel(i32 %x, i32 %y, i32 %z) {
  %a = and i32 %x, %y
  %o = or i32 %a, %z
  %p = mul i32 %x, 15
  %s = add i32 %o, %p
  %r = add i32 %s, %x
  ret i32 %r
}
