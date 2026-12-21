package R
  partial model FilterBase
    parameter Real T = 1;
    Real y(start = 0, fixed = true);
  end FilterBase;
  model FilterA
    extends FilterBase;
  equation
    der(y) = -y / T;
  end FilterA;
  model FilterB
    extends FilterBase;
    parameter Real gain = 2 "only in FilterB";
  equation
    der(y) = (gain - y) / T;
  end FilterB;

  partial model CBase
    parameter Real k = 1;
    Real x(start = 1, fixed = true);
  end CBase;
  model C1
    extends CBase;
  equation
    der(x) = -k * x;
  end C1;
  model C2 "has its own parameter and a nested slot"
    extends CBase;
    parameter Real onlyC2 = 5 "only in C2";
    replaceable FilterA filter constrainedby FilterBase;
  equation
    der(x) = -k * x + onlyC2 + filter.y;
  end C2;
  model C3 "has a structural parameter"
    extends CBase;
    parameter Integer n = 2 "array size, fixed by OMC";
    Real v[n];
  equation
    der(x) = -k * x;
    for i in 1:n loop
      v[i] = i * x;
    end for;
  end C3;

  partial package PBase
    constant Real factor;
  end PBase;
  package PA
    extends PBase(factor = 1);
  end PA;
  package PB
    extends PBase(factor = 10);
  end PB;

  model A
    parameter Real kA = 4;
    replaceable C1 c(k = kA) constrainedby CBase "constrainedby, declaration modifier";
    replaceable C1 u(k = kA) "no constrainedby, declaration modifier";
    replaceable model M = C1 constrainedby CBase;
    M m;
    replaceable package P = PA constrainedby PBase;
    Real z = P.factor;
    C1 fixedC "not replaceable";
    model NR = C1 "non-replaceable class";
    NR nr;
    final replaceable C1 fin "final replaceable";
  end A;

  model Top
    A a;
  end Top;
end R;
