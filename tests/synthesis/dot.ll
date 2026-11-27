target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"

@data = global [8 x i32] zeroinitializer, align 4

define i32 @kernel() {
entry:
  %x0 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 0), align 4
  %y0 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 4), align 4
  %p0 = mul i32 %x0, %y0
  %a0 = add i32 0, %p0
  %x1 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 1), align 4
  %y1 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 5), align 4
  %p1 = mul i32 %x1, %y1
  %a1 = add i32 %a0, %p1
  %x2 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 2), align 4
  %y2 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 6), align 4
  %p2 = mul i32 %x2, %y2
  %a2 = add i32 %a1, %p2
  %x3 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 3), align 4
  %y3 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 7), align 4
  %p3 = mul i32 %x3, %y3
  %a3 = add i32 %a2, %p3
  ret i32 %a3
}
