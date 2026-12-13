target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"
@live = global [6 x i32] [i32 3, i32 5, i32 7, i32 11, i32 13, i32 17], align 4
define i32 @kernel(i32 %x, i32 %y, i32 %z) {
  %v0 = load i32, ptr @live, align 4
  %v1 = load i32, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 1), align 4
  %v2 = load i32, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 2), align 4
  %v3 = load i32, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 3), align 4
  %v4 = load i32, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 4), align 4
  %v5 = load i32, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 5), align 4
  %product = mul i32 %x, %y
  ; Each old value is independently observable in memory. The integration test
  ; checks actual pre-allocation MIR for values live across the generated loop.
  %w0 = add i32 %product, %v0
  %w1 = add i32 %product, %v1
  %w2 = add i32 %product, %v2
  %w3 = add i32 %product, %v3
  %w4 = add i32 %product, %v4
  %w5 = add i32 %product, %v5
  store i32 %w0, ptr @live, align 4
  store i32 %w1, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 1), align 4
  store i32 %w2, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 2), align 4
  store i32 %w3, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 3), align 4
  store i32 %w4, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 4), align 4
  store i32 %w5, ptr getelementptr ([6 x i32], ptr @live, i32 0, i32 5), align 4
  %d0 = add i32 %v0, %v0
  %h1 = add i32 %d0, %v1
  %d1 = add i32 %h1, %h1
  %h2 = add i32 %d1, %v2
  %d2 = add i32 %h2, %h2
  %h3 = add i32 %d2, %v3
  %d3 = add i32 %h3, %h3
  %h4 = add i32 %d3, %v4
  %d4 = add i32 %h4, %h4
  %h5 = add i32 %d4, %v5
  %a = add i32 %product, %h5
  %b = add i32 %a, %x
  %c = add i32 %b, %y
  %r = add i32 %c, %z
  ret i32 %r
}
