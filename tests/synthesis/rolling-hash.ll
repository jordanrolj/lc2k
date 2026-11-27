target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"

@data = global [6 x i32] zeroinitializer, align 4

define i32 @kernel(i32 %a, i32 %b) {
entry:
  %g0 = load i32, ptr getelementptr ([6 x i32], ptr @data, i32 0, i32 0), align 4
  %m0 = mul i32 %a, 15
  %h0 = add i32 %m0, %g0
  %g1 = load i32, ptr getelementptr ([6 x i32], ptr @data, i32 0, i32 1), align 4
  %m1 = mul i32 %b, 15
  %h1 = add i32 %m1, %g1
  %g2 = load i32, ptr getelementptr ([6 x i32], ptr @data, i32 0, i32 2), align 4
  %m2 = mul i32 %h0, 15
  %h2 = add i32 %m2, %g2
  %g3 = load i32, ptr getelementptr ([6 x i32], ptr @data, i32 0, i32 3), align 4
  %m3 = mul i32 %h1, 15
  %h3 = add i32 %m3, %g3
  %g4 = load i32, ptr getelementptr ([6 x i32], ptr @data, i32 0, i32 4), align 4
  %m4 = mul i32 %h2, 15
  %h4 = add i32 %m4, %g4
  %g5 = load i32, ptr getelementptr ([6 x i32], ptr @data, i32 0, i32 5), align 4
  %m5 = mul i32 %h3, 15
  %h5 = add i32 %m5, %g5
  %result = add i32 %h4, %h5
  ret i32 %result
}
