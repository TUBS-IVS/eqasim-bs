---
title: Cost of a car kilometer
order: 50
text: What a kilometer by car costs in the mode choice, for whom, and why.
short: Car costs
features:
- driving_cost_per_car
data:
- driving_costs_2025
settings:
  driving_cost_parts: Which parts of the cost of a car are counted per kilometer.
  driving_cost_energy_factor: A factor on all energy prices for price scenarios.
  driving_cost_car_constant_shift_u: A value added to the constant of the car, which stays zero and serves the calibration and trials.
code:
- braunschweig/costs/driving_costs.py
- braunschweig/costs/attach.py
names:
- drivingCostPerKm
numbers:
  price_year: {table: eqasim-data/data/braunschweig/costs/driving_costs_2025.csv, where: {key: price_diesel_eur_per_l}, column: reference_period, show: text}
  company_users: {table: eqasim-data/data/braunschweig/costs/driving_costs_2025.csv, where: {key: company_private_use_users}, column: value, show: count}
  company_free: {table: eqasim-data/data/braunschweig/costs/driving_costs_2025.csv, where: {key: company_free_energy_users}, column: value, show: count}
  upkeep_mean: {table: eqasim-data/data/braunschweig/costs/driving_costs_2025.csv, where: {key: upkeep_mean_eur_per_km}, column: value, show: text}
---
A mode choice model weighs the cost of a trip against its duration. With the setting `driving_cost_per_car_enabled`, the
cost of a car kilometer depends on the car. Without it, one value applies to every car and every person.

The cost contains the energy and the upkeep, which comprises maintenance, repair, tires and lubricants. Since these
expenses grow with each kilometer, drivers pay them directly. The loss of value is not included, as it mostly depends on
age and is hardly perceived. The prices of fuel and of electricity at
home are those of [[n:price_year]].

The energy cost results from the price and the consumption of the drive type and engine size. For electric cars, it also
depends on whether they mainly charge at home. The upkeep averages [[n:upkeep_mean]] EUR per kilometer over all cars
(an assumption) and is larger for larger engines.

A person pays for the own car. Without one, the mean of the household's cars applies, and otherwise the mean of the
residents' cars. The price is set before the household decides which car is used for a trip. Therefore, it can differ
from the cost of the car that is actually driven.

Drivers of company cars pay no upkeep, since the employer or the leasing rate covers it. In a survey, the employer also
paid the energy for [[n:company_free]] of [[n:company_users]] users with private use. The model draws this share for the
company cars, whose kilometers then cost nothing.

The new costs are lower on average than the former single value, and the constant of the car is unchanged. Therefore,
the share of car trips is somewhat higher until the mode choice is calibrated. Mode shares with the costs per car are
not to be interpreted before this calibration.
