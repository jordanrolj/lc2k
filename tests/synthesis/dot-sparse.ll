target triple = "lc2k-unknown-none"
target datalayout = "e-p:32:32-i32:32-n32-S32"

@data = global [8 x i32] zeroinitializer, align 4

define i32 @kernel() {
entry:
  %x0 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 0), align 4
  %y0 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 4), align 4
  %xz0 = icmp eq i32 %x0, 0
  br i1 %xz0, label %join0, label %check0
check0:
  %yz0 = icmp eq i32 %y0, 0
  br i1 %yz0, label %join0, label %product0
product0:
  %p0 = mul i32 %x0, %y0
  %a0 = add i32 0, %p0
  br label %join0
join0:
  %s0 = phi i32 [ 0, %entry ], [ 0, %check0 ], [ %a0, %product0 ]
  %x1 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 1), align 4
  %y1 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 5), align 4
  %xz1 = icmp eq i32 %x1, 0
  br i1 %xz1, label %join1, label %check1
check1:
  %yz1 = icmp eq i32 %y1, 0
  br i1 %yz1, label %join1, label %product1
product1:
  %p1 = mul i32 %x1, %y1
  %a1 = add i32 %s0, %p1
  br label %join1
join1:
  %s1 = phi i32 [ %s0, %join0 ], [ %s0, %check1 ], [ %a1, %product1 ]
  %x2 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 2), align 4
  %y2 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 6), align 4
  %xz2 = icmp eq i32 %x2, 0
  br i1 %xz2, label %join2, label %check2
check2:
  %yz2 = icmp eq i32 %y2, 0
  br i1 %yz2, label %join2, label %product2
product2:
  %p2 = mul i32 %x2, %y2
  %a2 = add i32 %s1, %p2
  br label %join2
join2:
  %s2 = phi i32 [ %s1, %join1 ], [ %s1, %check2 ], [ %a2, %product2 ]
  %x3 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 3), align 4
  %y3 = load i32, ptr getelementptr ([8 x i32], ptr @data, i32 0, i32 7), align 4
  %xz3 = icmp eq i32 %x3, 0
  br i1 %xz3, label %join3, label %check3
check3:
  %yz3 = icmp eq i32 %y3, 0
  br i1 %yz3, label %join3, label %product3
product3:
  %p3 = mul i32 %x3, %y3
  %a3 = add i32 %s2, %p3
  br label %join3
join3:
  %s3 = phi i32 [ %s2, %join2 ], [ %s2, %check3 ], [ %a3, %product3 ]
  ret i32 %s3
}
