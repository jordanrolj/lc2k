target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"

@data = global [8 x i32] zeroinitializer, align 4

define i32 @kernel(i32 %x, i32 %y) {
entry:
  %g0 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 0), align 4
  %in0 = add i32 %x, %g0
  %g1 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 1), align 4
  %in1 = add i32 %in0, %g1
  %g2 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 2), align 4
  %in2 = add i32 %in1, %g2
  %g3 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 3), align 4
  %in3 = add i32 %in2, %g3
  %g4 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 4), align 4
  %in4 = add i32 %in3, %g4
  %g5 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 5), align 4
  %in5 = add i32 %in4, %g5
  %g6 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 6), align 4
  %in6 = add i32 %in5, %g6
  %g7 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 7), align 4
  %in7 = add i32 %in6, %g7
  %bypass = icmp eq i32 %x, -1
  br i1 %bypass, label %bypass_return, label %apply

bypass_return:
  ret i32 %in7

apply:
  %slice = and i32 %in7, %y
  %empty = icmp eq i32 %slice, 0
  br i1 %empty, label %zero, label %consume

zero:
  ret i32 0

consume:
  %or0 = or i32 %slice, %g0
  %out0 = xor i32 %or0, -1
  %or1 = or i32 %out0, %g1
  %out1 = xor i32 %or1, -1
  %or2 = or i32 %out1, %g2
  %out2 = xor i32 %or2, -1
  %or3 = or i32 %out2, %g3
  %out3 = xor i32 %or3, -1
  %or4 = or i32 %out3, %g4
  %out4 = xor i32 %or4, -1
  %or5 = or i32 %out4, %g5
  %out5 = xor i32 %or5, -1
  %or6 = or i32 %out5, %g6
  %out6 = xor i32 %or6, -1
  %or7 = or i32 %out6, %g7
  %out7 = xor i32 %or7, -1
  ret i32 %out7
}
