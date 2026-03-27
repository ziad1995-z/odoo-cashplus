from odoo import models, fields, api
from odoo.exceptions import ValidationError, UserError
from datetime import timedelta

class CashDay(models.Model):
    _name = 'cash.day'
    _description = 'Cash Day'

    date = fields.Date(required=True)
    user_id = fields.Many2one('res.users', string='Employee', required=True, default=lambda self: self.env.user)
    branch_id = fields.Many2one('cash.branch', string='Caisse', required=False, default=lambda self: self._default_branch_id())

    shift = fields.Selection(
        [('first', 'First half'), ('second', 'Second half'), ('full', 'Full day')],
        string='Shift',
        required=False,
        default=lambda self: self._default_shift(),
    )

    solde_initial = fields.Float(string="Solde début")

    state = fields.Selection(
        [('draft', 'Draft'), ('confirmed', 'Confirmed')],
        default='draft',
        required=True,
        copy=False,
    )

    line_ids = fields.One2many('cash.line', 'day_id')
    discompte_ids = fields.One2many('cash.discompte', 'day_id')

    total_operations = fields.Float(compute="_compute_totals", store=True)
    total_discompte = fields.Float(compute="_compute_totals", store=True)
    difference = fields.Float(compute="_compute_difference")

    @api.depends(
        'solde_initial',
        'line_ids.cash_in',
        'line_ids.cash_out',
        'line_ids.fawatir',
        'line_ids.compte_in',
        'line_ids.compte_out',
        'line_ids.recharge',
        'line_ids.autre_plus',
        'line_ids.autre_minus',
        'discompte_ids.montant',
    )
    def _compute_totals(self):
        for rec in self:
            total = rec.solde_initial

            for l in rec.line_ids:
                total += l.cash_in
                total -= l.cash_out
                total += l.fawatir
                total += l.compte_in
                total -= l.compte_out
                total += l.recharge
                total += l.autre_plus
                total -= l.autre_minus

            dis = sum(d.montant for d in rec.discompte_ids)

            rec.total_operations = total
            rec.total_discompte = dis

    @api.depends('total_operations', 'total_discompte')
    def _compute_difference(self):
        for rec in self:
            rec.difference = rec.total_discompte - rec.total_operations

    def _get_previous_balance(self, date_value, branch_id, shift_value, exclude_id=None):
        if not date_value:
            return 0.0
        if shift_value not in ('first', 'second', 'full'):
            return 0.0
        if not branch_id:
            return 0.0

        if shift_value == 'full':
            domain = [('date', '<', date_value), ('branch_id', '=', branch_id)]
        elif shift_value == 'second':
            # Second half depends on first half of the same date (same caisse)
            domain = [('date', '=', date_value), ('branch_id', '=', branch_id), ('shift', '=', 'first')]
        else:
            # First half depends on second half of the previous date (same caisse)
            d = fields.Date.from_string(date_value)
            prev_date = fields.Date.to_string(d - timedelta(days=1))
            domain = [('date', '=', prev_date), ('branch_id', '=', branch_id), ('shift', '=', 'second')]

        if isinstance(exclude_id, int):
            domain.append(('id', '!=', exclude_id))

        # Use sudo() here so employees can *compute* continuity balances
        # without getting access to edit/see other employee journals.
        previous_day = self.sudo().search(domain, order='date desc, id desc', limit=1)
        return previous_day.total_operations if previous_day else 0.0

    def _get_allowed_branches_for_user(self, user):
        return self.env['cash.branch'].sudo().search([
            '|', '|',
            ('single_user_id', '=', user.id),
            ('first_user_id', '=', user.id),
            ('second_user_id', '=', user.id),
        ])

    def _get_default_branch_for_user(self, user):
        branches = self._get_allowed_branches_for_user(user)
        if not branches:
            raise UserError("You are not assigned to any caisse. Ask admin to configure your caisse.")
        if len(branches) > 1:
            raise UserError("You are assigned to multiple caisses. Ask admin to choose a default or use admin account.")
        return branches[0]

    def _default_branch_id(self):
        if self.env.user.has_group('base.group_system'):
            return False
        try:
            return self._get_default_branch_for_user(self.env.user).id
        except UserError:
            return False

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if not self.env.user.has_group('base.group_system'):
            if not vals.get('branch_id'):
                branch = self._get_default_branch_for_user(self.env.user)
                vals['branch_id'] = branch.id
            if not vals.get('shift') and vals.get('branch_id'):
                branch = self.env['cash.branch'].browse(vals['branch_id'])
                vals['shift'] = self._get_shift_for_user_and_branch(self.env.user, branch)
        return vals

    def action_confirm(self):
        for rec in self:
            if rec.state == 'confirmed':
                continue
            if not rec.branch_id:
                rec.branch_id = rec._get_default_branch_for_user(rec.user_id)
            if not rec.shift:
                rec.shift = rec._get_shift_for_user_and_branch(rec.user_id, rec.branch_id)
            if rec.solde_initial != rec._get_previous_balance(rec.date, rec.branch_id.id, rec.shift, exclude_id=rec.id):
                rec.solde_initial = rec._get_previous_balance(rec.date, rec.branch_id.id, rec.shift, exclude_id=rec.id)
            rec.state = 'confirmed'
        return True

    def action_reset_to_draft(self):
        # Only admin should see the button (enforced in view),
        # but keep a server-side safety check.
        if not self.env.user.has_group('base.group_system'):
            raise UserError("Only administrators can reset a confirmed journal to draft.")
        self.write({'state': 'draft'})
        return True

    def _prepare_line_commands_from_day(self, day):
        return [
            (0, 0, {
                'cash_in': line.cash_in,
                'cash_out': line.cash_out,
                'fawatir': line.fawatir,
                'compte_in': line.compte_in,
                'compte_out': line.compte_out,
                'recharge': line.recharge,
                'autre_plus': line.autre_plus,
                'autre_minus': line.autre_minus,
                'observation': line.observation,
            })
            for line in day.line_ids
        ]

    def _prepare_discompte_commands_from_day(self, day):
        return [
            (0, 0, {
                'billet': dis.billet,
                'nombre': dis.nombre,
            })
            for dis in day.discompte_ids
        ]

    @api.onchange('date', 'branch_id')
    def _onchange_date_set_solde_initial(self):
        for rec in self:
            current_id = rec.id if isinstance(rec.id, int) else False

            if not rec.branch_id and not self.env.user.has_group('base.group_system') and rec.user_id:
                rec.branch_id = rec._get_default_branch_for_user(rec.user_id)

            if rec.branch_id and rec.user_id:
                rec.shift = rec._get_shift_for_user_and_branch(rec.user_id, rec.branch_id)

            if not rec.date or not rec.user_id or not rec.branch_id or not rec.shift:
                rec.solde_initial = 0.0
                rec.line_ids = [(5, 0, 0)]
                rec.discompte_ids = [(5, 0, 0)]
                continue

            existing_domain = [('date', '=', rec.date), ('user_id', '=', rec.user_id.id), ('branch_id', '=', rec.branch_id.id)]
            if current_id:
                existing_domain.append(('id', '!=', current_id))

            existing_day = self.search(existing_domain, limit=1)
            if existing_day:
                rec.solde_initial = existing_day.solde_initial
                rec.line_ids = [(5, 0, 0)] + rec._prepare_line_commands_from_day(existing_day)
                rec.discompte_ids = [(5, 0, 0)] + rec._prepare_discompte_commands_from_day(existing_day)
                return {
                    'warning': {
                        'title': 'Date already exists',
                        'message': 'Existing journal data for this employee and date has been loaded.',
                    }
                }

            rec.line_ids = [(5, 0, 0)]
            rec.discompte_ids = [(5, 0, 0)]
            rec.solde_initial = rec._get_previous_balance(rec.date, rec.branch_id.id, rec.shift, exclude_id=current_id)

    @api.model_create_multi
    def create(self, vals_list):
        is_admin = self.env.user.has_group('base.group_system')
        for vals in vals_list:
            date_value = vals.get('date')
            requested_user_id = vals.get('user_id')
            if not is_admin and requested_user_id and requested_user_id != self.env.user.id:
                raise UserError("You can only create journal entries for your own user.")

            user_id = requested_user_id or self.env.user.id
            vals['user_id'] = user_id

            branch_id = vals.get('branch_id')
            if not branch_id:
                branch_id = self._get_default_branch_for_user(self.env['res.users'].browse(user_id)).id
                vals['branch_id'] = branch_id

            branch = self.env['cash.branch'].browse(branch_id)
            shift_value = vals.get('shift') or self._get_shift_for_user_and_branch(self.env['res.users'].browse(user_id), branch)
            vals['shift'] = shift_value
            vals['solde_initial'] = self._get_previous_balance(date_value, branch_id, shift_value)
        return super().create(vals_list)

    def write(self, vals):
        is_admin = self.env.user.has_group('base.group_system')
        if not is_admin and 'user_id' in vals and vals['user_id'] != self.env.user.id:
            raise UserError("You cannot change journal owner to another user.")
        if not is_admin and 'branch_id' in vals:
            allowed_ids = self._get_allowed_branches_for_user(self.env.user).ids
            if vals['branch_id'] not in allowed_ids:
                raise UserError("You are not allowed to use this caisse.")

        if not is_admin and any(rec.state == 'confirmed' for rec in self):
            # Allow admin-only changes on confirmed journals
            raise UserError("This journal is confirmed and cannot be modified.")

        date_or_user_changed = 'date' in vals or 'user_id' in vals or 'shift' in vals or 'branch_id' in vals
        result = super().write(vals)

        if date_or_user_changed:
            for rec in self:
                new_initial = rec._get_previous_balance(rec.date, rec.branch_id.id, rec.shift, exclude_id=rec.id)
                if rec.solde_initial != new_initial:
                    super(CashDay, rec).write({'solde_initial': new_initial})

        return result

    @api.constrains('date', 'user_id', 'branch_id')
    def _check_unique_date(self):
        for rec in self:
            if not rec.date or not rec.user_id or not rec.branch_id:
                continue
            duplicate = self.search(
                [('date', '=', rec.date), ('user_id', '=', rec.user_id.id), ('branch_id', '=', rec.branch_id.id), ('id', '!=', rec.id)],
                limit=1,
            )
            if duplicate:
                raise ValidationError(
                    "A journal already exists for this employee and date."
                )

    def _default_shift(self):
        return 'full'

    def _get_shift_for_user_and_branch(self, user, branch):
        if not branch:
            return 'full'
        if branch.shift_mode == 'single':
            if branch.single_user_id and branch.single_user_id != user:
                raise UserError("You are not assigned to this caisse.")
            return 'full'

        # two_shifts
        if branch.first_user_id and branch.first_user_id == user:
            return 'first'
        if branch.second_user_id and branch.second_user_id == user:
            return 'second'
        raise UserError("You are not assigned to this caisse.")


class CashLine(models.Model):
    _name = 'cash.line'

    day_id = fields.Many2one('cash.day')

    cash_in = fields.Float()
    cash_out = fields.Float()
    fawatir = fields.Float()
    compte_in = fields.Float()
    compte_out = fields.Float()
    recharge = fields.Float()
    autre_plus = fields.Float()
    autre_minus = fields.Float()

    observation = fields.Selection([
        ('charges', 'Charges'),
        ('virement', 'Virement bancaire'),
        ('reglage', 'Réglage caisse'),
        ('autre', 'Autre'),
    ])


class CashDiscompte(models.Model):
    _name = 'cash.discompte'

    day_id = fields.Many2one('cash.day')

    billet = fields.Selection([
        ('200', '200'),
        ('100', '100'),
        ('50', '50'),
        ('20', '20'),
        ('10', '10'),
        ('5', '5'),
        ('2', '2'),
        ('1', '1'),
        ('0.5', '0.5'),
    ], string="Billets et pièces")
    nombre = fields.Integer()
    montant = fields.Float(compute="_compute_montant", store=True)

    @api.depends('billet', 'nombre')
    def _compute_montant(self):
        for rec in self:
            billet_value = float(rec.billet) if rec.billet else 0.0
            rec.montant = billet_value * rec.nombre