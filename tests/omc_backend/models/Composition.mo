package Composition "Models for build.class_choices: every kind of replaceable slot"
  partial model Base
    parameter Real k = 1;
    output Real y;
  end Base;

  model One
    extends Base;
  equation
    y = k * time;
  end One;

  model Two
    extends Base;
    parameter Real onlyTwo = 20;
  equation
    y = onlyTwo * time;
  end Two;

  model Singular "Instantiates, but has one equation too many"
    extends Base;
  equation
    y = time;
    y = 2 * time;
  end Singular;

  model Failing "Fails its run"
    extends Base;
  equation
    y = time;
    assert(time < 0.5, "too late");
  end Failing;

  model Three
    extends Base;
    parameter Integer n = 2;
    parameter Real v[n] = fill(3, n);
  equation
    y = sum(v) * time;
  end Three;

  model Warns "Translates with a warning"
    extends Base;
    parameter Real p(start = 1);
    Real x(start = 1);
  equation
    der(x) = -p * x;
    y = x;
  end Warns;

  model Capped "Runs with a warning: x leaves its max"
    extends Base;
    Real x(start = 0, fixed = true, max = 1);
  equation
    der(x) = 2;
    y = x;
  end Capped;

  model Noted "Loads the Modelica Standard Library, which OMC notifies about"
    extends Base;
    Modelica.Blocks.Sources.Constant c(k = 1);
  equation
    y = c.y * time;
  end Noted;

  function missing "Has no C implementation, so the linker fails"
    input Real u;
    output Real y;
    external "C" y = mtools_no_such_function(u);
  end missing;

  model Unlinked "Translates, but the generated code doesn't link"
    extends Base;
  equation
    y = missing(time);
  end Unlinked;

  model Filter
    parameter Real g = 1;
  end Filter;

  model FilterFive
    extends Filter(g = 5);
  end FilterFive;

  model WithFilter
    extends Base;
    replaceable Filter filter;
  equation
    y = (100 + filter.g) * time;
  end WithFilter;

  package Medium
    constant Real rho = 1;
  end Medium;

  package Water
    extends Medium(rho = 1000);
  end Water;

  partial model HolderBase
    replaceable package P = Medium;
  end HolderBase;

  model Holder
    extends HolderBase;
    replaceable One c constrainedby Base;
    replaceable model M = One constrainedby Base;
    replaceable One wheels[2] constrainedby Base;
    final replaceable One fixedC;
    model Local = One;
    M m;
    output Real cy = c.y;
    output Real my = m.y;
    output Real rho = P.rho * time;
    output Real wy = wheels[1].y + wheels[2].y;
  end Holder;

  model Pinned "Has a component that is final and not replaceable"
    final One pinnedC;
  end Pinned;

  model Reselected "Redeclares slots of Holder without replaceable, in the extends clause"
    extends Holder(redeclare model M = One, redeclare One c);
  end Reselected;

  model ReselectedAgain "Redeclares the slot M as replaceable further out than Reselected"
    extends Reselected(redeclare replaceable model M = Two);
  end ReselectedAgain;

  model RedeclaredReplaceable "Redeclares a class slot of Holder as replaceable, in the extends clause"
    extends Holder(redeclare replaceable model M = One);
  end RedeclaredReplaceable;

  model RedeclaredInComponent "Redeclares slots of a Holder without replaceable, in a modifier"
    Holder h(redeclare model M = One, redeclare One c);
  end RedeclaredInComponent;

  model Direct "Redeclares slots of Holder without replaceable, in its own elements"
    extends Holder;
    redeclare One c;
    redeclare model M = One;
  end Direct;

  model Finalized "Fixes the classes of a Holder by final redeclarations"
    Holder h(redeclare final model M = Two, redeclare final One c);
  end Finalized;

  model FinalizedByExtends "Fixes the classes of a Holder by final redeclarations of an extends clause"
    extends Holder(redeclare final model M = Two, redeclare final One c);
  end FinalizedByExtends;

  model Shadow "Has a local package with the name of the top-level one below"
    package Alt
      model Impl
        parameter Real k = 1;
        output Real y = -time;
      end Impl;
    end Alt;
    replaceable One c constrainedby Base;
    replaceable model M = One constrainedby Base;
    M m;
    annotation (experiment(StopTime = 1, Interval = 0.5));
  end Shadow;

  package Extras
    model Four
      extends Base;
    equation
      y = 4 * time;
    end Four;

    model Filtered
      extends WithFilter;
    end Filtered;

    model Flagged "Names compiler options, and is also reached through inheritance"
      parameter Real p = 2;
      Holder h;
      annotation (__OpenModelica_commandLineOptions = "-d=evaluateAllParameters --zeroMQFileSuffix=\"a\\b\"");
    end Flagged;

    model Stepped "Names its solver, and is also reached through inheritance"
      Holder h;
      annotation (__OpenModelica_simulationFlags(s = "euler"));
    end Stepped;

    model Timed "Names its experiment, and is also reached through inheritance"
      Holder h;
      annotation (experiment(StartTime = 0.5, StopTime = 2, Interval = 0.25, Tolerance = 1e-4));
    end Timed;

    model Tuned "Names compiler options and an experiment, and is also reached through inheritance"
      parameter Real p = 2;
      Holder h;
      annotation (experiment(StartTime = 0.5, StopTime = 2, Interval = 0.25),
        __OpenModelica_commandLineOptions = "-d=evaluateAllParameters");
    end Tuned;

    model Faulty "Exists, but OMC can't instantiate it"
      extends Composition.Nowhere;
    end Faulty;
  end Extras;

  package Derived "Its classes are all inherited, so existClass is false for them"
    extends Extras;
  end Derived;

  model LongForm "A replaceable class defined in place, which OMC's instance tree doesn't expand"
    replaceable model R
      Real z = 1;
    end R;
    Clock clk;
    type Mode = enumeration(low, high);
    Mode mode = Mode.low;
  end LongForm;

  package Library
    replaceable model F = Filter constrainedby Filter;
  end Library;

  model Defaults "Slots under elements whose class OMC's instance tree doesn't expand"
    replaceable model M = WithFilter constrainedby Base;
    replaceable package P = Library;
    replaceable model InPlace
      extends Base;
      replaceable Filter filter;
    equation
      y = filter.g * time;
    end InPlace;
    replaceable type T = Real;
    M m;
    P.F f;
    InPlace i;
    WithFilter off if false;
    output Real my = m.y;
    output Real fg = f.g * time;
    output Real iy = i.y;
  end Defaults;

  model Extended "Has a slot that WithFilter, the class it replaces, doesn't have"
    extends Base;
    replaceable Filter extra;
  equation
    y = extra.g * time;
  end Extended;

  package MoreLibrary
    extends Library;
    replaceable model G = Filter constrainedby Filter;
  end MoreLibrary;

  package Redeclared "Class slots that an enclosing modification redeclares"
    model ByExtends
      extends Composition.Defaults(redeclare model M = Extended, redeclare type T = Real);
    end ByExtends;

    model ByComponent
      Composition.Defaults d(redeclare package P = MoreLibrary);
    end ByComponent;

    model ByShortClass
      replaceable model N = Composition.Defaults(redeclare model M = Extended);
      N n;
    end ByShortClass;

    model ByDeclaration "A redeclared component keeps the modifications of its declaration"
      replaceable Composition.Holder c(redeclare model M = Extended);
    end ByDeclaration;

    model ByLongClass "Redeclares to a class that can't be looked up from outside N"
      replaceable model N
        extends Composition.Defaults(redeclare model M = Local);
        model Local = Composition.WithFilter;
      end N;
      N n;
    end ByLongClass;
  end Redeclared;

  package Lexical "A redeclaration names the M of its package, not the M of a class that extends the one it is in"
    model Holder
      replaceable model M = Composition.One constrainedby Composition.Base;
      M m;
    end Holder;

    package Outer "Only the package's M has the slot extra"
      model M = Composition.Extended;

      model Base
        Holder h(redeclare model M = M);
      end Base;

      model Derived
        extends Base;
        replaceable model M = Composition.One;
      end Derived;
    end Outer;

    package Own "Only the derived class's M has the slot extra"
      model M = Composition.One;

      model Base
        Holder h(redeclare model M = M);
      end Base;

      model Derived
        extends Base;
        replaceable model M = Composition.Extended;
      end Derived;
    end Own;
  end Lexical;

  package Packaged
    replaceable model F = One constrainedby Base;
  end Packaged;

  package RichPackaged
    extends Packaged(redeclare model F = Extended);
  end RichPackaged;

  package Propagated "A class slot passed on to an element's own slot; only Extended, the class in effect, has extra"
    model Holder
      replaceable model M = Composition.One constrainedby Composition.Base;
      M m;
    end Holder;

    model Sys
      replaceable model M = Composition.One constrainedby Composition.Base;
      Holder h(redeclare model M = M);
      output Real my = h.m.y;
    end Sys;

    model Top
      extends Sys(redeclare model M = Composition.Extended);
    end Top;

    model Inherited "Passes on a slot that it inherits"
      extends Slot;
      Holder h(redeclare model M = M);
      output Real my = h.m.y;
    end Inherited;

    model Slot
      replaceable model M = Composition.One constrainedby Composition.Base;
    end Slot;

    model TopInherited
      extends Inherited(redeclare model M = Composition.Extended);
    end TopInherited;

    model Enclosed "Passes on a slot of the class around it"
      replaceable model M = Composition.One constrainedby Composition.Base;
      model Inner
        Holder h(redeclare model M = M);
      end Inner;
      Inner i;
      output Real my = i.h.m.y;
    end Enclosed;

    model TopEnclosed
      extends Enclosed(redeclare model M = Composition.Extended);
    end TopEnclosed;

    model Twice
      replaceable model N = Composition.One constrainedby Composition.Base;
      Sys s(redeclare model M = N);
      output Real my = s.my;
    end Twice;

    model TopTwice
      extends Twice(redeclare model N = Composition.Extended);
    end TopTwice;

    model Member "Passes on a member of a package slot"
      replaceable package Q = Composition.Packaged;
      Holder h(redeclare model M = Q.F);
      output Real my = h.m.y;
    end Member;

    model TopMember
      extends Member(redeclare package Q = Composition.RichPackaged);
    end TopMember;

    model Itself "Redeclares a slot as itself, which OMC rejects but still prints a tree of"
      extends Slot(redeclare model M = M);
    end Itself;
  end Propagated;

  model MarkedFilter "A filter with a parameter that shows where it was put"
    extends Filter;
    parameter Real mark = 1;
  end MarkedFilter;

  model ExtraFilter "A filter with a slot of its own"
    extends Filter;
    replaceable Filter extra;
  end ExtraFilter;

  package ExtraLibrary
    extends Library(redeclare model F = ExtraFilter);
  end ExtraLibrary;

  model Typed "Elements typed by class slots, and short classes of them"
    replaceable model M = One constrainedby Base;
    replaceable package P = Library;
    M m;
    model N = M;
    N n;
    P.F f;
    model Q = P.F;
    Q q;
  end Typed;

  model TypedTop
    Typed t;
  end TypedTop;

  model DefaultsTop
    Defaults d;
    replaceable model Nested = Defaults;
    Nested n;
    annotation (experiment(StopTime = 1, Interval = 0.5));
  end DefaultsTop;

  model 'My Top' "A quoted name with a space"
    Holder h;
  end 'My Top';

  model Masked "Has an element named like its own top-level package"
    Holder h;
    One Composition;
  end Masked;

  model Fixed "Has classes that aren't replaceable, which OMC's instance tree leaves out"
    model Inner = One;
    model Long
      extends Base;
    end Long;
    replaceable model Slot = One constrainedby Base;
  end Fixed;

  model Rewired "Redeclares a class that Fixed leaves not replaceable, as replaceable"
    extends Fixed(redeclare replaceable model Inner = Two);
  end Rewired;

  model HoldsFixed
    Fixed m;
    ShortFixed s;
  end HoldsFixed;

  model ShortFixed = Fixed;

  model HoldsBoth
    Fixed m;
    HoldsBad o;
  end HoldsBoth;

  model HoldsBad "Has a class that isn't replaceable and that OMC can't instantiate"
    model Bad = Nowhere;
    Real x = 1;
  end HoldsBad;

  model OwnsBad
    HoldsBad o;
  end OwnsBad;

  model Broken "Exists, but OMC can't instantiate it"
    extends Composition.Nowhere;
  end Broken;

  model Top
    Holder h;
    annotation (experiment(StopTime = 1, Interval = 0.5));
  end Top;

  model Euler "Names its solver, which a model that extends this one does not inherit"
    Holder h;
    annotation (experiment(StopTime = 1, Interval = 0.5), __OpenModelica_simulationFlags(s = "euler"));
  end Euler;

  model Flags "Names compiler options, which a model that extends this one does not inherit"
    parameter Real p = 2;
    Holder h;
    output Real py = p * time;
    annotation (experiment(StopTime = 1, Interval = 0.5),
      __OpenModelica_commandLineOptions = "-d=evaluateAllParameters --zeroMQFileSuffix=\"a\\b\"");
  end Flags;

  model BracedFlags "Compiler options holding and ending in the braces and quotes around a printed expression"
    parameter Real p = 2;
    annotation (__OpenModelica_commandLineOptions = "-d=evaluateAllParameters --zeroMQFileSuffix={\"}\\{");
  end BracedFlags;

  model MarkedFlags "Compiler options holding the texts that could delimit a printed expression"
    parameter Real p = 2;
    annotation (__OpenModelica_commandLineOptions = "-d=evaluateAllParameters --zeroMQFileSuffix=<mtools>{x}</mtools>");
  end MarkedFlags;

  model InheritedFlags "Inherits an annotation with compiler options, which OMC doesn't apply"
    extends Flags;
  end InheritedFlags;
end Composition;

package Alt "A second top-level package, whose name Composition.Shadow reuses"
  model Impl
    extends Composition.Base;
  equation
    y = 8 * time;
  end Impl;
end Alt;
