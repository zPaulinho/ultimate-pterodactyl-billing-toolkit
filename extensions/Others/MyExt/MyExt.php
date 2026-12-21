<?php

namespace Paymenter\Extensions\Others\MyExt;

use App\Attributes\ExtensionMeta;
use App\Classes\Extension\Extension;

#[ExtensionMeta(
    name: 'MyExt',
    description: 'A MyExt extension',
    version: '1.0.0',
    author: 'Test Author',
)]
class MyExt extends Extension
{
    public function boot()
    {
        // Register routes, views, middleware, policies, permissions, navigation
    }
}
