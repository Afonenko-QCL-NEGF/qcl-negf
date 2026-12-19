"""Условная верхняя оценка ошибки полной спектральной массы.

Требуются общая положительная мера h без константы, её верхняя
граница W и измеренные с известной точностью значения h.
Все массивы здесь относятся к одному радиальному кольцу, энергия в E0.
"""
from __future__ import annotations

import math

import numpy as np

from .equilibrium import _require

_ORDER = 12
_HEIGHT = 256.


def _adj(x):
    return x.swapaxes(-1, -2).conj()


def _sym(x):
    return .5*(x+_adj(x))


def _density(x):
    return 1j*(x-_adj(x))


def _size(x):
    return float(np.linalg.norm(x)/np.sqrt(x.shape[-1]))


def _quadrature(order):
    x, w = np.polynomial.legendre.leggauss(order)
    return .5*(x+1.), .5*w


def _horizontal(y, step, height, count, delta, order):
    """Интегрируем по полным ячейкам, в том числе по двум половинам у концов."""
    x, w = _quadrature(order)
    nodes = np.arange(1-order, order+1)
    weights = np.zeros(len(y))
    for start, intervals, lo, hi in ((-1, 1, .5, 1.), (0, count-1, 0., 1.), (count-1, 1, 0., .5)):
        t = lo+(hi-lo)*x[:, None]
        for j in nodes:
            others = nodes[nodes != j]
            part = (hi-lo)*(w @ np.prod((t-others)/(j-others), axis=1))
            i = _ORDER+start+j
            weights[i:i+intervals] += part
    _require(abs(weights.sum()-count) <= 1e-11*count, "BDD mass quadrature weights")
    mass = step*_density(np.einsum("i,ijk->jk", weights, y))/(2*np.pi)
    # Остаток полиномиальной интерполяции для каждого простого полюса
    # ограничивается попарно по двум узлам вокруг середины промежутка.
    v = height/step
    d = np.arange(order)+.5
    error = count*np.prod(d*d/np.where(d <= v, d*d+v*v, 2*v*d))/(np.pi*v)
    # При ||δh||≤δ по операторной норме прямой суммы периодов
    # ||δY||≤δ/[η(η−δ)] во всех узлах, включая центральные.
    _require(height > delta, "BDD mass resolvent height")
    measurement = step*delta*np.sum(abs(weights))/(np.pi*height*(height-delta))
    return mass, float(error), float(measurement)


def _vertical(height, top, degree=8):
    """Ограничение остатка Гаусса на [y,min(2y,top)] для всех полюсов."""
    x, w = _quadrature(degree)
    a = height
    y, weights, remainder = [], [], 0.
    while a < top:
        b = min(2*a, top)
        y.append(a+(b-a)*x)
        weights.append((b-a)*w/np.pi)
        remainder += ((b-a)/a)**(2*degree+1)
        a = b
    error = remainder/(np.pi*(2*degree+1)*math.comb(2*degree, degree)**2)
    return np.concatenate(y), np.concatenate(weights), float(error)


def _samples(count, radius, shift, side):
    """По одному набору измеренных h для каждой вертикали и её контактов."""
    m = abs(shift)
    reach = radius*m
    local = np.array([-23, -17, -12, -8, -5, -3, -2, -1, 0, 1, 2, 4, 7, 11, 16, 22])
    near = np.array([-9, -5, -3, -1, 0, 2, 4, 8])
    far = np.array([-4, -1, 0, 3])
    selected = [local]
    for j in range(1, radius+1):
        support = near if j == 1 else far if j <= 3 else np.array([0])
        selected.extend((support-j*m, support+j*m))
    index = count*side+np.unique(np.concatenate(selected))
    index = index[(index >= -reach-_ORDER) & (index < count+reach+_ORDER)]
    if len(index) < 32:
        # При малом поле соседние полосы перекрываются.
        index = np.unique(np.r_[index, np.linspace(-reach, count-1+reach, 12).round().astype(int)])
    return index


class _Disc:
    """Необходимое матричное условие Пика, включая верхнюю границу массы h."""

    def __init__(self, z, h, width, delta):
        self.z = z
        self.delta = delta
        n, r, _ = h.shape
        self.r = r
        c = 1./(z.conj()[None, :]-z[:, None])
        gram = (h[:, None]-_adj(h)[None, :])*c[:, :, None, None]
        joint = np.empty(((n+1)*r, (n+1)*r), complex)
        joint[:r, :r] = width
        joint[r:, :r] = h.reshape(n*r, r)
        joint[:r, r:] = _adj(joint[r:, :r])
        joint[r:, r:] = gram.transpose(0, 2, 1, 3).reshape(n*r, n*r)
        del gram
        # При ||D||≤δ одна и та же блочная ошибка данных порождает
        # возмущение DR + R†D†. Его покрывает δ(Π + R†R), где Π —
        # проектор на строки измерений, R=[1,C]. Столбец кандидата
        # дописываем при вычислении диска, сохраняя перекрёстный член.
        design = np.column_stack((np.ones(n), c))
        cover = delta*(_adj(design) @ design+np.diag(np.r_[0., np.ones(n)]))
        for i in range(r):
            joint[i::r, i::r] += cover
        chol = np.linalg.cholesky(_sym(joint))
        del joint
        inv = np.linalg.solve(_adj(chol), np.eye(len(chol)))
        self.base = inv[:r]
        self.left = inv[r:].reshape(n, -1)
        self.right = (-_adj(h) @ inv[r:].reshape(n, r, -1)).reshape(n, -1)
        self.right -= delta*(design @ inv.reshape(n+1, -1))

    def evaluate(self, z):
        """Все допустимые X(z) лежат в centre + sqrt(A) Z sqrt(B), ‖Z‖₂≤1."""
        d = 1./(self.z.conj()[None, :]-z[:, None])
        u = (d @ self.left).reshape(len(d), self.r, -1)+self.base
        v = (d @ self.right).reshape(len(d), self.r, -1)
        eye = np.eye(self.r)
        b = _sym(np.linalg.inv(u @ _adj(u)))
        centre = -(v @ _adj(u)+(.5j/z.imag)[:, None, None]*eye) @ b
        v += centre @ u
        tau = self.delta*np.sum(abs(d)**2, axis=1)
        a = _sym((.5/z.imag)[:, None, None]*_density(centre)-v @ _adj(v))
        a += tau[:, None, None]*eye
        return centre, a, b, tau


class _Periods:
    """Физическая цепь. Концы исключаются одновременно через две строки каждого периода."""

    def __init__(self, h, frame, ends, radius, voltage):
        self.radius = radius
        self.offset = voltage*np.arange(-radius, radius+1)
        self.r = frame.shape[1]
        self.ends = ends
        self.h = h
        self.frame = frame
        self.val, vectors = np.linalg.eigh(h)
        self.legs = vectors.T @ np.column_stack((frame, np.eye(len(h))[:, [0, -1]]))
        hop, left, right = ends
        n = len(self.offset)
        self.link = np.zeros((2*n, 2*n))
        self.link[0, 0], self.link[-1, -1] = left, right
        col = np.arange(1, 2*n-1, 2)
        self.link[col, col+1] = self.link[col+1, col] = hop

    def tails(self, edges, top):
        """Сумма по физическим проекторам всей цепи, включая оба торца."""
        hop, left, right = self.ends
        n, nz = len(self.offset), len(self.h)
        full = np.kron(np.eye(n), self.h)
        full[np.diag_indices_from(full)] -= np.repeat(self.offset, nz)
        full[0, 0] += left
        full[-1, -1] += right
        j = np.arange(1, n)*nz
        full[j-1, j] = full[j, j-1] = hop
        e, vectors = np.linalg.eigh(full)
        first = self.radius*nz
        u = self.frame.T @ vectors[first:first+nz]
        return tuple((u*(np.arctan2(top, t)/np.pi)) @ u.T for t in (e-edges[0], edges[1]-e))

    def flow(self, z, sigma):
        """Блоки от центра к каждому периоду и в обратном направлении."""
        n, r, mid = len(self.offset), self.r, self.radius
        t = z[:, None]+self.offset
        bare = (self.legs.T*(1./(t[:, :, None]-self.val))[:, :, None, :]) @ self.legs
        v = bare[:, :, :, :r] @ sigma
        g = bare+v @ np.linalg.solve(np.eye(r)-v[:, :, :r], bare[:, :, :r])
        ends = np.zeros((len(z), n, 2, n, 2), complex)
        i = np.arange(n)
        ends[:, i, :, i, :] = g[:, :, r:, r:].transpose(1, 0, 2, 3)
        joined = np.linalg.solve(np.eye(2*n)-self.link @ ends.reshape(len(z), 2*n, 2*n),
                                 np.broadcast_to(self.link, (len(z), 2*n, 2*n)))
        joined = joined.reshape(len(z), n, 2, n, 2)
        left = g[:, mid, None, :r, r:] @ joined[:, mid].transpose(0, 2, 1, 3) @ g[:, :, r:, :r]
        right = g[:, :, :r, r:] @ joined[:, :, :, mid] @ g[:, mid, None, r:, :r]
        left[:, mid] += g[:, mid, :r, :r]
        right[:, mid] += g[:, mid, :r, :r]
        return left, right


def _radius(left, right):
    a = np.linalg.eigvalsh(_sym(left))
    b = np.linalg.eigvalsh(_sym(right))
    return np.sqrt(np.mean(np.maximum(a, 0.)*np.maximum(b, 0.), axis=-1))


def _response(chain, disc, z):
    """Оценка передачи неопределённости h до центрального блока через резольвенту."""
    r = chain.r
    sigma, a, b, tau = disc.evaluate((z[:, None]+chain.offset).ravel())
    sigma, a, b = [v.reshape(len(z), -1, r, r) for v in (sigma, a, b)]
    la, lb = np.linalg.eigvalsh(a), np.linalg.eigvalsh(b)
    if not (la.min() >= 0. and lb.min() > 0. and tau.max() < 1.):
        raise np.linalg.LinAlgError("BDD mass Pick disc")
    left, right = chain.flow(z, sigma)
    p = left @ a @ _adj(left)
    q = _adj(right) @ b @ right
    linear = _radius(p, q).sum(axis=1)
    aa, bb = la[:, :, -1], lb[:, :, -1]
    residual = _radius((p*bb[:, :, None, None]).sum(axis=1),
                       (q*aa[:, :, None, None]).sum(axis=1))/z.imag
    crude = np.sqrt(np.max(aa*bb, axis=1))/(z.imag**2*(1.-tau.max()))
    return left[:, chain.radius], np.minimum(crude, linear+residual)


def integrate_mass(axis, y, sigma, width, *, h, frame, ends, radius, shift, step, delta):
    """На входе для Y должно быть 12 дополнительных центров с каждой стороны."""
    guard = (len(sigma)-len(y)+2*_ORDER)//2
    count = len(y)-2*_ORDER
    eta = float(axis[0].imag)
    high = float(np.max(np.linalg.eigvalsh(width)))
    top = max(_HEIGHT*math.sqrt(max(1., high)), 2.*eta)
    edges = [axis[guard].real-step/2., axis[-guard-1].real+step/2.]
    chain = _Periods(h, frame, ends, radius, shift*step)
    bare = chain.tails(edges, top)
    middle, grid, measured = _horizontal(y, step, eta, count, delta, _ORDER)
    coarse = _horizontal(y, step, eta, count, delta, 8)[0]
    heights, weight, vertical = _vertical(eta, top)
    halo = float(high/(top*top-high))
    matrix = middle.copy()
    error = grid+measured
    parts = []
    for side, endpoint in enumerate(edges):
        pins = guard+_samples(count, radius, shift, side)
        disc = _Disc(axis[pins], sigma[pins], width, delta)
        integral = np.zeros_like(matrix)
        radius_error = 0.
        for start in range(0, len(heights), 2):
            sl = slice(start, start+2)
            v, bound = _response(chain, disc, endpoint+1j*heights[sl])
            integral += np.einsum("i,ijk->jk", weight[sl], v)
            radius_error += float(weight[sl] @ bound)
        del disc
        wing = bare[side]+(1-2*side)*_sym(integral)
        matrix += wing
        minimum = float(np.linalg.eigvalsh(wing).min())
        budget = radius_error+vertical+halo
        error += budget
        parts.append(dict(trace=float(np.trace(wing).real), minimum=minimum, pins=len(pins),
                          disc=radius_error, quadrature=vertical, high=halo, budget=budget))
    residual = _size(matrix-np.eye(len(width)))
    return dict(residual=residual, budget=error, worst=error+residual, sides=parts,
                main_trace=float(np.trace(middle).real),
                main_quadrature=grid, main_measurement=measured, coarse_gap=_size(middle-coarse),
                total_minimum=float(np.linalg.eigvalsh(matrix).min()), top=top)
