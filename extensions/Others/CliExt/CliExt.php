<?php

namespace Paymenter\Extensions\Others\CliExt;

use App\Attributes\ExtensionMeta;
use App\Classes\Extension\Extension;

#[ExtensionMeta(
    name: 'CliExt',
    description: 'A CliExt extension',
    version: '1.0.0',
    author: 'Author',
)]
class CliExt extends Extension
{
    public function boot()
    {
        // Register routes, views, middleware, policies, permissions, navigation
    }
}
