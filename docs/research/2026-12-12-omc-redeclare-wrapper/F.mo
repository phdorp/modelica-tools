package F
  model B
    replaceable R.C1 c constrainedby R.CBase;
    final replaceable model FM = R.C1 constrainedby R.CBase;
    FM fm;
    final R.C1 fc "final, not replaceable";
  end B;
  model TopF "c made final by an outer redeclare"
    B b(redeclare final R.C1 c);
  end TopF;
  model TopF2 "c made final by a final modifier on the component"
    B b(final c);
  end TopF2;
end F;
