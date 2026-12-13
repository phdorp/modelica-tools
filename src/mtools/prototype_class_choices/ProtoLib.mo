// PROTOTYPE, throwaway: a tiny library with every slot kind, for prototype_class_choices.
package ProtoLib
  package Media
    partial package PartialMedium
      constant Real cp;
    end PartialMedium;
    package Air
      extends PartialMedium(cp = 1005);
    end Air;
    package Water
      extends PartialMedium(cp = 4186);
    end Water;
  end Media;

  package Guidance
    partial model Base
      output Real u;
    end Base;
    model PN
      extends Base;
      parameter Real nav_gain = 3;
    equation
      u = nav_gain;
    end PN;
    model PurePursuit
      extends Base;
      parameter Real lookahead = 2;
    equation
      u = 1 / lookahead;
    end PurePursuit;
  end Guidance;

  package PU
    partial model Base
      output Real cmd;
    end Base;
    model Simple
      extends Base;
    equation
      cmd = 0;
    end Simple;
    model Advanced
      extends Base;
      replaceable ProtoLib.Guidance.PN guidance constrainedby ProtoLib.Guidance.Base;
    equation
      cmd = guidance.u;
    end Advanced;
  end PU;

  package Tire
    partial model Base
      parameter Real mu = 1;
      output Real f;
    end Base;
    model Linear
      extends Base;
    equation
      f = mu;
    end Linear;
    model Pacejka
      extends Base;
      parameter Real B = 10;
    equation
      f = mu * sin(B);
    end Pacejka;
  end Tire;

  model Vehicle
    replaceable package Medium = ProtoLib.Media.Air constrainedby ProtoLib.Media.PartialMedium;
    replaceable ProtoLib.PU.Simple processing_unit constrainedby ProtoLib.PU.Base;
    replaceable model TireModel = ProtoLib.Tire.Linear constrainedby ProtoLib.Tire.Base;
    TireModel front, rear;
    Real heat = Medium.cp;
  end Vehicle;
end ProtoLib;
