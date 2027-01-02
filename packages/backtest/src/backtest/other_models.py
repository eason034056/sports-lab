"""Ways to fit a player prediction that are not LightGBM.

Trees cut every input into steps, so they need many steps for a straight line or a product.

``fit_linear`` adds one weight per input. It moves least with the noise of single games.
``fit_network`` is a small neural network, the average of three that start differently. It is
smooth and can learn a product, such as minutes times output per minute.
``fit_catboost`` is another kind of boosted trees. All nodes of one level ask the same question.

The settings were chosen once, before any score, and are not tuned.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np
from models.estimators import BoosterModel

# A weight is pulled toward zero as strongly as by this many rows.
LINEAR_PULL = 1000.0
# An input further from its mean than this many SDs is cut there.
FARTHEST = 5.0
LAYERS = (64, 32)
STARTS = 3
PASSES = 10
BATCH = 1024
STEP = 1e-3
DECAY = 1e-4
CATBOOST = {"n_estimators": 400, "learning_rate": 0.06, "max_depth": 6, "random_state": 0}


class Fitted(Protocol):
    def predict(self, inputs: np.ndarray) -> np.ndarray: ...


@dataclass(frozen=True, slots=True)
class _Scale:
    """Brings every input to mean 0 and SD 1. An empty value becomes the mean."""

    mean: np.ndarray
    spread: np.ndarray

    @classmethod
    def of(cls, inputs: np.ndarray) -> _Scale:
        known = np.isfinite(inputs)
        count = np.maximum(known.sum(axis=0), 1)
        mean = np.where(known, inputs, 0.0).sum(axis=0) / count
        spread = np.sqrt((np.where(known, inputs - mean, 0.0) ** 2).sum(axis=0) / count)
        # A constant input says nothing in the fit, so it may not move a later prediction.
        constant = spread <= 1e-9 * np.maximum(1.0, np.abs(mean))
        return cls(mean, np.where(constant, np.inf, spread))

    def __call__(self, inputs: np.ndarray) -> np.ndarray:
        scaled = (np.where(np.isfinite(inputs), inputs, self.mean) - self.mean) / self.spread
        return np.clip(scaled, -FARTHEST, FARTHEST)


@dataclass(frozen=True, slots=True)
class _Linear:
    scale: _Scale
    weights: np.ndarray
    start: float

    def predict(self, inputs: np.ndarray) -> np.ndarray:
        return self.start + self.scale(inputs) @ self.weights


def fit_linear(inputs: np.ndarray, target: np.ndarray) -> Fitted:
    scale = _Scale.of(inputs)
    scaled = scale(inputs)
    middle, start = scaled.mean(axis=0), float(target.mean())
    centered = scaled - middle
    pulled = centered.T @ centered + LINEAR_PULL * np.eye(inputs.shape[1])
    weights = np.linalg.solve(pulled, centered.T @ (target - start))
    return _Linear(scale, weights, start - float(middle @ weights))


@dataclass(frozen=True, slots=True)
class _Network:
    scale: _Scale
    starts: list[list[np.ndarray]]
    mean: float
    spread: float

    def predict(self, inputs: np.ndarray) -> np.ndarray:
        scaled = self.scale(inputs).astype(np.float32)
        found = np.mean([_forward(layers, scaled)[-1][:, 0] for layers in self.starts], axis=0)
        return self.mean + self.spread * found.astype(np.float64)


def fit_network(inputs: np.ndarray, target: np.ndarray) -> Fitted:
    scale = _Scale.of(inputs)
    mean, spread = float(target.mean()), float(target.std()) or 1.0
    scaled = scale(inputs).astype(np.float32)
    wanted = ((target - mean) / spread).astype(np.float32)[:, None]
    starts = [_train(scaled, wanted, seed) for seed in range(STARTS)]
    return _Network(scale, starts, mean, spread)


def _forward(layers: list[np.ndarray], inputs: np.ndarray) -> list[np.ndarray]:
    """Return the values of every layer. ``layers`` holds weights and offsets in turn."""
    values = [inputs]
    for place in range(0, len(layers), 2):
        now = values[-1] @ layers[place] + layers[place + 1]
        values.append(now if place == len(layers) - 2 else np.maximum(now, 0.0))
    return values


def _train(inputs: np.ndarray, target: np.ndarray, seed: int) -> list[np.ndarray]:
    """Fit by Adam, with steps that shrink to zero."""
    rng = np.random.default_rng(seed)
    sizes = (inputs.shape[1], *LAYERS, 1)
    layers: list[np.ndarray] = []
    for before, after in zip(sizes, sizes[1:], strict=False):
        layers.append(rng.normal(0, np.sqrt(2 / before), (before, after)).astype(np.float32))
        layers.append(np.zeros(after, dtype=np.float32))
    slow = [np.zeros_like(layer) for layer in layers]
    square = [np.zeros_like(layer) for layer in layers]
    batches = max(1, len(inputs) // BATCH)
    done = 0
    for _ in range(PASSES):
        for chosen in np.array_split(rng.permutation(len(inputs)), batches):
            size = STEP * (1 - done / (PASSES * batches))
            done += 1
            slopes = _slopes(layers, inputs[chosen], target[chosen])
            for place, slope in enumerate(slopes):
                slow[place] = 0.9 * slow[place] + 0.1 * slope
                square[place] = 0.999 * square[place] + 0.001 * slope**2
                move = slow[place] / (1 - 0.9**done)
                move = move / (np.sqrt(square[place] / (1 - 0.999**done)) + 1e-8)
                pull = DECAY * layers[place] if place % 2 == 0 else 0.0
                layers[place] = (layers[place] - size * (move + pull)).astype(np.float32)
    return layers


def _slopes(layers: list[np.ndarray], inputs: np.ndarray, target: np.ndarray) -> list[np.ndarray]:
    """Return how the mean of half the squared misses changes with every weight and offset."""
    values = _forward(layers, inputs)
    miss = (values[-1] - target) / len(target)
    slopes: list[np.ndarray] = []
    for place in range(len(layers) - 2, -1, -2):
        before = values[place // 2]
        slopes[:0] = [before.T @ miss, miss.sum(axis=0)]
        if place:
            miss = (miss @ layers[place].T) * (before > 0)
    return slopes


def fit_catboost(inputs: np.ndarray, target: np.ndarray) -> Fitted:
    return BoosterModel.train("catboost", "mean", CATBOOST, inputs, target, None)
