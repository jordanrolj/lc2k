target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"

define i32 @kernel(i32 %x) {
entry:
  %result = mul i32 %x, 15
  ret i32 %result
}
