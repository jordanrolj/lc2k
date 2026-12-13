target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"
@state = global i32 0, align 4
@extra = global i32 0, align 4
define i32 @kernel(i32 %x, i32 %a, i32 %b) {
entry:
  %old = load i32, ptr @state, align 4
  %saved = load i32, ptr @extra, align 4
  store i32 %a, ptr @state, align 4
  %zero = icmp eq i32 %x, 0
  br i1 %zero, label %skip, label %multiply
skip:
  %skipped = add i32 %old, %saved
  ret i32 %skipped
multiply:
  %product = mul i32 %x, 63
  %or0 = or i32 %product, %x
  %n0 = xor i32 %or0, -1
  %or1 = or i32 %product, %a
  %n1 = xor i32 %or1, -1
  %or2 = or i32 %product, %b
  %n2 = xor i32 %or2, -1
  %or3 = or i32 %product, %old
  %n3 = xor i32 %or3, -1
  %or4 = or i32 %product, %saved
  %n4 = xor i32 %or4, -1
  %sum1 = add i32 %n0, %n1
  %sum2 = add i32 %n2, %n3
  %sum3 = add i32 %sum1, %sum2
  %out = add i32 %sum3, %n4
  store i32 %product, ptr @state, align 4
  ret i32 %out
}
