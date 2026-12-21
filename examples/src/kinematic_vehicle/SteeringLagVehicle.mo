within kinematic_vehicle;

model SteeringLagVehicle
  extends IKinematicVehicle;
  parameter Real tau = 1 "steering time constant";
  Real steering(start=0, fixed=true);
equation
  tau * der(steering) = phi - steering;
  der(px) = v_norm * cos(theta);
  der(py) = v_norm * sin(theta);
  der(theta) = v_norm / wheelbase * tan(steering);
initial equation
  px = 0;
  py = 0;
  theta = 0;
end SteeringLagVehicle;
